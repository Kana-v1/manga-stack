import numpy as np
import pandas as pd

def apply_popularity_penalty(S: pd.Series, n_readers: pd.Series, gamma: float = 0.15) -> pd.Series:
    """
    Returns penalized scores.
    
    Params:    
        S - popularity score per item
        n_readers - number of readers per item
        gamma - hyper param. Bigger gamma = bigger penalizatoin
    """
    
    popularity = np.log(n_readers)
    popularity = (popularity - popularity.min()) / (popularity.max() - popularity.min()) # normalize
    
    return S - gamma * popularity

def add_exploration_noise(S: pd.Series, alpha: pd.Series, sigma: float = 0.02) -> pd.Series:
    """
    Returns noised scores.
    
    Params:
        S - popularity score per item
        alpha - hyper param that is derived from the number of users
        sigma - hyper param that defines the magnitutde of noise
    """
    
    noise = np.random.normal(0, 1, size=len(S))
    return S + sigma * (1 - alpha) * noise
    
    