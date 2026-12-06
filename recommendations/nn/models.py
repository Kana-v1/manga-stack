import numpy as np
import torch
import torch.nn as nn
import torch.optim as optim
from torch.utils.data import Dataset, DataLoader
import scipy.sparse as sp
from tqdm import tqdm
import pandas as pd

import dataset


class TwoTower(nn.Module):
    """
    Two-Tower neural collaborative filtering model.

    Architecture:
    - User Tower: Embedding + Features → MLP → user_vector
    - Item Tower: Embedding + Features → MLP → item_vector
    - Score = user_vector · item_vector → sigmoid → probability
    """

    embedding_dim: int
    hidden_dims: list[int]
    dropout: float
    batch_size: int

    item_embeddings: nn.ModuleDict
    user_embeddings: nn.ModuleDict

    users_tower: nn.Sequential
    items_tower: nn.Sequential

    def __init__(self, embedding_dim: int = 64, hidden_dims: list[int] = [128, 64], dropout: float = 0.2, batch_size: int = 1024):
        super(TwoTower, self).__init__()

        self.embedding_dim = embedding_dim
        self.hidden_dims = hidden_dims
        self.dropout = dropout
        self.batch_size = batch_size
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

    def train_nn(
        self,
        train_set: dataset.TrainSet,
        n_epochs: int = 10,
        batch_size: int = 1024,
        lr: float = 0.001,
        negative_ratio: int = 4,
        use_gpu: bool = True,
    ):
        """
        Train model

        train_matrix: User-item interaction matrix
        negative_ratio : Negative samples per positive sample
        """
        self._build_towers(train_set.users, train_set.items)

        device = torch.device("cuda" if use_gpu and torch.cuda.is_available() else "cpu")

        train_data = train_set.ratings

        user_num = train_data["user_id"].max() + 1
        item_num = train_data["item_id"].max() + 1

        train_matrix = sp.dok_matrix((user_num, item_num), dtype=np.float32)
        for _, user, item, rating in train_data[["user_id", "item_id", "rating"]].itertuples():
            train_matrix[user, item] = rating

        # Convert to COO format for efficient sampling
        interactions = train_matrix.tocoo()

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

            for output_dim in self.hidden_dims:
                layers.extend(
                    [
                        nn.Linear(input_dim, output_dim),
                        nn.ReLU(),
                        nn.BatchNorm1d(output_dim),
                        nn.Dropout(self.dropout),
                    ]
                )
                input_dim = output_dim

            layers.append(nn.Linear(input_dim, self.embedding_dim))

            return nn.Sequential(*layers)

        # item embeddings
        item_embeddings_dims = dict[str, tuple[int, int]]()  # key: (num_values, embedding_dim)

        n_decades = int(item_features["decade"].max() + 1)
        n_items = len(item_features)

        item_embeddings_dims["decade"] = (n_decades, n_decades + 1)
        item_embeddings_dims["id"] = (n_items, self.embedding_dim)

        # user embeddings
        user_embeddings_dims = dict[str, tuple[int, int]]()
        n_ages = int(user_features["age"].max() + 1)
        n_occupations = int(user_features["occupation"].max() + 1)
        n_regions = int(user_features["zip_region"].max() + 1)
        n_users = len(user_features)

        user_embeddings_dims["age"] = (n_ages, int(n_ages * 1.5))
        user_embeddings_dims["occupation"] = (n_occupations, int(n_occupations + 1))
        user_embeddings_dims["zip_region"] = (n_regions, self.embedding_dim)
        user_embeddings_dims["id"] = (n_users, self.embedding_dim)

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
