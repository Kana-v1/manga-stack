import numpy as np
import torch
import torch.nn as nn
import torch.optim as optim
from torch.utils.data import Dataset, DataLoader
import scipy.sparse as sp
from tqdm import tqdm
import pandas as pd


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

    item_embeddings: nn.ModuleDict
    user_embeddings: nn.ModuleDict

    users_tower: nn.Module
    items_tower: nn.Module

    def __init__(self, embedding_dim: int = 64, hidden_dims: list[int] = [128, 64], dropout: float = 0.2):
        super(TwoTower, self).__init__()

        self.embedding_dim = embedding_dim
        self.hidden_dims = hidden_dims
        self.dropout = dropout
        self.item_embeddings = nn.ModuleDict()
        self.user_embeddings = nn.ModuleDict()

    def _train(self, user_features: pd.DataFrame, item_features: pd.DataFrame):
        self._build_towers(user_features, item_features)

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

        def build_tower(input_dim: int) -> nn.Module:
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
        item_embeddings_dims = dict[str, tuple[int, int]]() # key: (num_values, embedding_dim)
        
        n_decades = int(item_features["decade"].max() + 1)
        n_items = len(item_features)
        
        item_embeddings_dims['decade'] = (n_decades, n_decades + 1)
        item_embeddings_dims['id'] = (n_items, self.embedding_dim)
        
        # user embeddings
        user_embeddings_dims = dict[str, tuple[int, int]]()
        n_ages = int(user_features["age"].max() + 1)
        n_occupations = int(user_features["occupation"].max() + 1)
        n_regions = int(user_features["zip_region"].max() + 1)
        n_users = len(user_features)

        user_embeddings_dims['age'] = (n_ages, int(n_ages * 1.5))
        user_embeddings_dims['occupation'] = (n_occupations, int(n_occupations + 1))
        user_embeddings_dims['zip_region'] = (n_regions, self.embedding_dim)
        user_embeddings_dims['id'] = (n_users, self.embedding_dim)
        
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

