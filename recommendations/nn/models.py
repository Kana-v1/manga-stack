import os
from typing import Any

import numpy as np
import torch
import torch.nn as nn
import torch.optim as optim
from dataclasses import asdict, dataclass
from tqdm import tqdm
import pandas as pd

import dataset


class TwoTower(nn.Module):
    """
    Two-Tower neural collaborative filtering model.

    Architecture:
    - User Tower: Embedding + Features -> MLP -> user_vector
    - Item Tower: Embedding + Features -> MLP -> item_vector
    - Score = user_vector · item_vector -> sigmoid -> probability
    """

    model_config: ModelConfig
    training_config: TrainingConfig

    item_embeddings: nn.ModuleDict
    user_embeddings: nn.ModuleDict

    users_tower: nn.Sequential
    items_tower: nn.Sequential
    
    history: dict[str, list[float]] # train history

    def __init__(self, embedding_dim: int = 64, hidden_dims: list[int] = [128, 64], dropout: float = 0.2):
        super(TwoTower, self).__init__()

        self.model_config = ModelConfig(embedding_dim=embedding_dim, hidden_dims=hidden_dims, dropout=dropout)

        self.item_embeddings = nn.ModuleDict()
        self.user_embeddings = nn.ModuleDict()

    def forward(
        self,
        u_gender: torch.Tensor,  # (batch_size,)
        u_age: torch.Tensor,
        u_occupation: torch.Tensor,
        u_zip: torch.Tensor,
        u_idx: torch.Tensor,
        i_genres: torch.Tensor,
        i_decades: torch.Tensor,
        i_idx: torch.Tensor,
    ) -> torch.Tensor:
        user_vector = self._encode_users(u_gender, u_age, u_occupation, u_zip, u_idx)
        item_vector = self._encode_items(i_genres, i_decades, i_idx)

        # dot product per row
        scores = (user_vector * item_vector).sum(dim=1)  # (B,)

        return scores

    def save(self) -> str:
        params = {**asdict(self.model_config), **asdict(self.training_config)}
        name = "2t_" + "_".join(f"{k}={v}" for k, v in params.items()).replace(" ", "") + ".pt"

        folder = os.path.join(os.path.dirname(os.path.abspath(__file__)), "weights")
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, name)

        torch.save(
            {
                "model_config": asdict(self.model_config),  # to rebuild
                "training_config": asdict(self.training_config),  # to know which run
                "history": self.history,  # to compare
                "state_dict": self.state_dict(),  # the weights
            },
            path,
        )
        
        return path

    @classmethod
    def load(
        cls,
        path: str,
        dataset: dataset.TrainSet,
    ) -> TwoTower:
        ckpt = torch.load(path)
        model = cls(**ckpt["model_config"])  # same __init__ args
        model._build_towers(dataset.users, dataset.items)  # same shapes
        model.load_state_dict(ckpt["state_dict"])  # copy weights
        model.eval()
        
        return model

    def train_nn(
        self,
        train_set: dataset.TrainSet,
        n_epochs: int = 10,
        batch_size: int = 1024,
        lr: float = 0.001,
        negative_ratio: int = 4,
        use_gpu: bool = True,
    ) -> None:
        """
        Train model

        negative_ratio : Negative samples per positive sample

        Returns:
        history - train_loss history
        """
        self._build_towers(train_set.users, train_set.items)

        self.training_config = TrainingConfig(
            batch_size=batch_size,
            n_epochs=n_epochs,
            lr=lr,
            negative_ratio=negative_ratio,
        )

        data = DataSet(train_set, negative_ratio=negative_ratio)

        device = torch.device("cuda" if use_gpu and torch.cuda.is_available() else "cpu")
        print(f"\nUsing device: {device}")

        dataloader = torch.utils.data.DataLoader(dataset=data, batch_size=batch_size, shuffle=True, drop_last=True)

        self.to(device)
        model = self

        n_params = sum(p.numel() for p in model.parameters() if p.requires_grad)
        print(f"  Model parameters: {n_params:,}\n")

        criterion = nn.BCEWithLogitsLoss()
        optimizer = optim.Adam(model.parameters(), lr=lr, weight_decay=1e-5)

        print("Training...")
        self.history = {"train_loss": []}

        best_loss = float("inf")
        patience_counter = 0
        early_stopping_patience = 5  # Stop if no improvement for 5 epochs

        for epoch in range(n_epochs):
            model.train()
            epoch_loss = 0.0

            progress_bar = tqdm(dataloader, desc=f"Epoch {epoch+1}/{n_epochs}")

            for batch in progress_bar:
                u_gender, u_age, u_occupation, u_zip, u_idxs, i_genres, i_decades, i_idxs, labels = batch

                u_gender = u_gender.to(device)
                u_age = u_age.to(device)
                u_occupation = u_occupation.to(device)
                u_zip = u_zip.to(device)
                u_idxs = u_idxs.to(device)
                i_genres = i_genres.to(device)
                i_decades = i_decades.to(device)
                i_idxs = i_idxs.to(device)
                labels = labels.float().to(device)  # Convert to float32

                # forward pass
                predictions = model(
                    u_gender,
                    u_age,
                    u_occupation,
                    u_zip,
                    u_idxs,
                    i_genres,
                    i_decades,
                    i_idxs,
                )

                # compute loss
                loss = criterion(predictions, labels)

                # backward pass
                optimizer.zero_grad()
                loss.backward()
                optimizer.step()

                # track loss
                epoch_loss += loss.item()

                # update progress bar
                progress_bar.set_postfix({"loss": loss.item()})

            avg_loss = epoch_loss / len(dataloader)
            self.history["train_loss"].append(avg_loss)

            print(f"epoch {epoch + 1} / {n_epochs} - Loss: {avg_loss:.4f}\n")

            # early stop
            if avg_loss < best_loss - 0.001:
                best_loss = avg_loss
                patience_counter = 0
            else:
                patience_counter += 1

            if patience_counter >= early_stopping_patience:
                print(f"early stopping triggered at epoch {epoch+1}")
                print(f"no improvement for {early_stopping_patience} epochs\n")
                print(f"best loss: {best_loss:.4f}\n")
                break

        print("TRAINING COMPLETE")

    def _build_towers(self, user_features: pd.DataFrame, item_features: pd.DataFrame):
        """
        item_features - one row per film, index item_id
            <genre>      vector 0/1, one col per genre
            decade       0..9

        user_features - one row per user, index user_id
            gender       0/1
            age          0..6
            occupation   0..20
            zip_region   0..9
        """

        def build_tower(input_dim: int) -> nn.Sequential:
            layers: list[nn.Module] = []

            for output_dim in self.model_config.hidden_dims:
                layers.extend(
                    [
                        nn.Linear(input_dim, output_dim),
                        nn.ReLU(),
                        nn.BatchNorm1d(output_dim),
                        nn.Dropout(self.model_config.dropout),
                    ]
                )
                input_dim = output_dim

            layers.append(nn.Linear(input_dim, self.model_config.embedding_dim))

            return nn.Sequential(*layers)

        # item embeddings
        item_embeddings_dims = dict[str, tuple[int, int]]()  # key: (num_values, embedding_dim)

        n_decades = int(item_features["decade"].max() + 1)
        n_items = len(item_features)

        item_embeddings_dims["decade"] = (n_decades, n_decades + 1)
        item_embeddings_dims["id"] = (n_items, self.model_config.embedding_dim)

        # user embeddings
        user_embeddings_dims = dict[str, tuple[int, int]]()
        n_ages = int(user_features["age"].max() + 1)
        n_occupations = int(user_features["occupation"].max() + 1)
        n_regions = int(user_features["zip_region"].max() + 1)
        n_users = len(user_features)

        user_embeddings_dims["age"] = (n_ages, int(n_ages * 1.5))
        user_embeddings_dims["occupation"] = (n_occupations, int(n_occupations + 1))
        user_embeddings_dims["zip_region"] = (n_regions, self.model_config.embedding_dim)
        user_embeddings_dims["id"] = (n_users, self.model_config.embedding_dim)

        # init embeddings
        for name, (num_values, dim) in user_embeddings_dims.items():
            embedding = nn.Embedding(num_values, dim)
            nn.init.normal_(embedding.weight, std=0.01)
            self.user_embeddings[name] = embedding

        for name, (num_values, dim) in item_embeddings_dims.items():
            embedding = nn.Embedding(num_values, dim)
            nn.init.normal_(embedding.weight, std=0.01)
            self.item_embeddings[name] = embedding

        # build towers
        n_genres = item_features.shape[1] - 1  # every column except "decade"
        n_genders = 1

        items_input_dim = sum(dim for _, dim in item_embeddings_dims.values())
        users_input_dim = sum(dim for _, dim in user_embeddings_dims.values())

        self.items_tower = build_tower(items_input_dim + n_genres)
        self.users_tower = build_tower(users_input_dim + n_genders)

    def _encode_users(
        self,
        u_gender: torch.Tensor,  # (batch_size,)
        u_age: torch.Tensor,
        u_occupation: torch.Tensor,
        u_zip: torch.Tensor,
        u_idx: torch.Tensor,
    ) -> torch.Tensor:
        gender_emb = u_gender.unsqueeze(1)  # (B,) -> (B, 1)
        age_emb = self.user_embeddings["age"](u_age)
        occup_emb = self.user_embeddings["occupation"](u_occupation)
        zip_emb = self.user_embeddings["zip_region"](u_zip)
        user_idx_emb = self.user_embeddings["id"](u_idx)

        user_input = torch.cat(
            [
                gender_emb,
                age_emb,
                occup_emb,
                zip_emb,
                user_idx_emb,
            ],
            dim=1,
        )

        return self.users_tower(user_input)

    def _encode_items(
        self,
        i_genres: torch.Tensor,
        i_decades: torch.Tensor,
        i_idx: torch.Tensor,
    ) -> torch.Tensor:
        decade_emb = self.item_embeddings["decade"](i_decades)
        genre_emb = i_genres
        idem_idx_emb = self.item_embeddings["id"](i_idx)

        item_input = torch.cat([decade_emb, genre_emb, idem_idx_emb], dim=1)

        return self.items_tower(item_input)


class DataSet(torch.utils.data.Dataset):
    negative_ratio: int

    n_users: int
    n_items: int

    user_features: dict[str, torch.Tensor]
    item_features: dict[str, torch.Tensor]

    positive_samples: list[tuple[int, int]]  # [(user_idx, item_idx)]

    user_items: dict

    def __init__(self, train_set: dataset.TrainSet, negative_ratio: int = 4):
        self.negative_ratio = negative_ratio
        self.n_users = len(train_set.users)
        self.n_items = len(train_set.items)

        # prepare positive sampling
        liked = train_set.ratings[train_set.ratings["rating"] >= 4]  # only ratings 4+ are counter as liked
        # convert id to row number (idx)
        user_idxs = train_set.users.index.get_indexer(pd.Index(liked["user_id"]))
        item_idxs = train_set.items.index.get_indexer(pd.Index(liked["item_id"]))

        self.positive_samples = list(zip(user_idxs.tolist(), item_idxs.tolist()))

        # store items for negative sampling
        self.user_items = dict()
        for user_idx, item_idx in self.positive_samples:
            if user_idx not in self.user_items:
                self.user_items[user_idx] = set()
            self.user_items[user_idx].add(item_idx)

        self._prepare_item_features(train_set.items)
        self._prepare_user_features(train_set.users)

    def _prepare_item_features(self, item_features_df: pd.DataFrame) -> None:
        """
        Convert item features to tensor format
        """

        decades = item_features_df["decade"].values

        genre_cols = item_features_df.columns.drop("decade")
        genres = item_features_df[genre_cols].to_numpy()  # (n_items, n_genres) array of 0/1

        self.item_features = {
            "decade": torch.tensor(decades, dtype=torch.long),
            "genre": torch.tensor(genres, dtype=torch.float),
        }

    def _prepare_user_features(self, user_features_df: pd.DataFrame) -> None:
        """
        Convert user features to tensor format
        """

        feature_cols = {
            "gender": torch.float,
            "age": torch.long,
            "occupation": torch.long,
            "zip_region": torch.long,
        }

        self.user_features = dict()

        for feature_col, tensor_type in feature_cols.items():
            features = user_features_df[feature_col].values
            self.user_features[feature_col] = torch.tensor(features, dtype=tensor_type)

    def __len__(self):
        return len(self.positive_samples) * (1 + self.negative_ratio)

    def __getitem__(self, idx: int) -> tuple[
        torch.Tensor, # u_gender
        torch.Tensor, # u_age
        torch.Tensor, # u_occupation
        torch.Tensor, # u_zip
        torch.Tensor, # u_idx
        torch.Tensor, # i_genres
        torch.Tensor, # i_decades
        torch.Tensor, # i_idx 
        torch.Tensor, # label
        ]:               
        """
        Get a training sample
        """

        # is positive or negative sample
        sample_idx = idx // (1 + self.negative_ratio)
        is_positive = idx % (1 + self.negative_ratio) == 0

        user_idx, item_idx = self.positive_samples[sample_idx]
        label = 1

        if not is_positive:
            item_idx = self._sample_negative_item(user_idx)
            label = 0

        uf = self.user_features
        itf = self.item_features

        return (
            uf["gender"][user_idx],
            uf["age"][user_idx],
            uf["occupation"][user_idx],
            uf["zip_region"][user_idx],
            torch.tensor(user_idx),
            itf["genre"][item_idx],
            itf["decade"][item_idx],
            torch.tensor(item_idx),
            torch.tensor(label),
        )

    def _sample_negative_item(self, user_idx: int) -> int:
        """
        Sample a random movie that user didn't rate
        """

        while True:
            item_idx = np.random.randint(0, self.n_items)
            if item_idx not in self.user_items.get(user_idx, set()):
                return item_idx


@dataclass(frozen=True)
class ModelConfig:
    embedding_dim: int
    hidden_dims: list[int]
    dropout: float


@dataclass(frozen=True)
class TrainingConfig:
    n_epochs: int
    batch_size: int
    lr: float

    negative_ratio: int
