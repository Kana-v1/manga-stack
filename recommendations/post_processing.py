import pandas as pd
import numpy as np

def apply_diversity(
    recs: pd.DataFrame,
    all_items: pd.DataFrame,
    k = 10,
    lambda_param = 0.5,
) -> pd.DataFrame:
    """
    Apply MMR diversity to the users recommendations
    
    `recs` - list of basic recommendations (n recommendations. e.g. 50). Contains
        a list of user ids ``user_id``
        a list of item ids ``item_id``
        a list of ratings(scores): ``rating``
        
    `all_items` - list of info about all known items. Contains
        a list of item ids ``item_id``
        a list of item genres ``genres``
        a list of item title ``title``
        
    `k` - final number of recommendations
    
    `lambda_param` - MMR balance parameter 
    """
    
    items_data: dict[int, set[str]] = {
        int(item_id): set(genres.split("|"))
        for item_id, genres in zip(all_items["item_id"], all_items["genres"])
    }
    
    user_candidates: dict[int, dict[int, float]] = {
        int(user_id): dict(zip(items["item_id"], items["rating"])) # type: ignore
        for user_id, items in recs.groupby("user_id")
    }
    
    users = []
    items_to_rec = []
    ratings = []
    
    for user_id, items in user_candidates.items():
        user_items, user_ratings = _diverse_user_recs(items, items_data, k, lambda_param)
        users.extend([user_id] * len(user_items))
        items_to_rec.extend(user_items)
        ratings.extend(user_ratings)

    
    return pd.DataFrame({"user_id": users, "item_id": items_to_rec, "rating": ratings})

def _diverse_user_recs(
    recs: dict[int, float], # {item_id: rating}
    items_data: dict[int, set[str]], # {item_id: <item_genres>}
    k: int,
    lambd: float,
)->tuple[list, list]:
    idx_to_id: dict[int, int] = dict()
    
    scores = np.ones(len(recs),dtype=float)
    i = 0
    for item_id, rating in recs.items():
        scores[i] = rating
        idx_to_id[i] = item_id
        i += 1
    
    selected_items_idxs = []
    remaining_idxs = list(range(len(scores)))
        
    # normalize to [0, 1]
    if scores.min() == scores.max():
        scores_norm = np.ones_like(scores)
    else:
        scores_norm = (scores - scores.min()) / (scores.max() - scores.min())
        
    
    # add the highest scored item first
    best_idx = int(np.argmax(scores_norm))
    selected_items_idxs.append(best_idx)
    remaining_idxs.remove(best_idx)
    
    def calc_items_similarity(idx1: int, idx2: int) -> float:
        genres1 = items_data[idx_to_id[idx1]]
        genres2 = items_data[idx_to_id[idx2]]
        
        same_genres = genres1 & genres2
        
        return len(same_genres) * 2 / (len(genres1) + len(genres2))
    
    for _ in range(k - 1):
        if not remaining_idxs:
            break
        
        best_mmr_score = -float('inf')
        best_idx = -1
        
        for item_idx in remaining_idxs:
            # calc max similarity to already selected items
            max_sim = 0.0
            
            for selected_item_idx in selected_items_idxs:
                similarity = calc_items_similarity(item_idx, selected_item_idx)
                max_sim = max(max_sim, similarity)
                
            relevance = scores_norm[item_idx]
            mmr_score = lambd * relevance - (1 - lambd) * max_sim
            
            if mmr_score > best_mmr_score:
                best_idx = item_idx
                best_mmr_score = mmr_score
                
        if best_idx != -1:
            selected_items_idxs.append(best_idx)
            remaining_idxs.remove(best_idx)
            
    items = [idx_to_id[idx] for idx in selected_items_idxs]
    # readjust ratings so that ndcg metric still measures properly (since we don't include pure mmr into the ratings)
    ratings = [float(k - pos) for pos in range(len(items))]  # 10.0, 9.0, 8.0, ...
    
    return items, ratings
            
    
                
            
        
        
    
    
    
    
    
    
    
    
    