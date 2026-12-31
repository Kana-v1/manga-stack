from collections.abc import Iterable

import recommend as rec
import dataset
import pandas as pd
from pathlib import Path
import diversity
from typing import Literal

"""
1. item to item similarity with EASE or ALS
2. content based scores from tags/description/etc
3. Blend: a * i2i + (1 - a) * content, where a = n_readers / (n_readers + 100)
4. to not always get the same result:
    - popularity penalty (score = score_norm - gamma * log_popularity_norm  # both scaled to 0..1)
    - diversity (MMR)
    - exploration score
    - exploration slot
"""


def main():
    user_id = dataset.MY_ID  # `python dataset.py me` saves what this user has read

    offline(user_id)

    k = 10
    noise_lvl = 0.02 # TODO: make these params randomized
    popularity_penalty = 0.15 
    items = online(user_id, k, popularity_penalty, noise_lvl)
    print(items)


def offline(user_id: int):
    """
    Train model    
    """

    items, interactions = dataset.load()

    user_known = interactions[interactions.user_id == user_id]  # items that are already in the library (either started or not)
    user_reads = user_known[user_known.chapters_read > 0]
    n_readers = interactions[interactions.chapters_read > 0].groupby("item_id")["user_id"].count()  # one number per item

    Sim = rec.i2i_similarity(interactions)
    C = rec.content_score(rec.item_vectors(items), items, user_reads.item_id)

    model = rec.score_candidates(Sim, C, n_readers, user_reads.item_id, user_known.item_id)
    model.to_pickle(_model_path(user_id))

    # store some scores for the items that are not included into the similarity scores. So we can recommend them in the exploration slot
    C_unknown = C.drop(Sim.index).drop(user_known.item_id, errors="ignore").nlargest(100)
    C_unknown.to_pickle(_model_path(user_id, prefix='unknown_scores'))


def online(
    user_id: int,
    k: int,
    gamma: float,
    sigma: float,
    exclude: Iterable[int] = (),
) -> dataset.Items:
    """
    Use pretrained model
    
    Params:
        user_id - user id to get recommendations for
        k - number of items to return
        gamma - hyper param that defines penalization for item popularity. Usually [0.1; 0.2]
        sigma - hyper param that defines noise addition to the final score. Usually [0.02; 0.05]
        exclude - item ids that must not be recommended, e.g. the ones from the previous recommendations
    """

    items, _ = dataset.load()
    model = pd.read_pickle(_model_path(user_id)).drop(exclude, errors="ignore")

    n_readers = model["n_readers"]
    S = rec.blend(model)

    # apply exploration stuff so that recSys does not always returns the same items
    
    S = diversity.apply_popularity_penalty(S, n_readers, gamma)
    S = diversity.add_exploration_noise(S, rec.confidence(n_readers), sigma)

    top = S.nlargest(k - 1)
    
    C_unknown = pd.read_pickle(_model_path(user_id, prefix='unknown_scores')).drop(exclude, errors="ignore")
    ids = top.index.append(C_unknown.sample(min(1, len(C_unknown))).index)
    
    result = items.set_index("item_id").loc[ids, ["title", "type", "genres"]]
    result["sim_score"] = top

    return result


def _model_path(user_id: int, prefix: str='') -> Path:
    return dataset.DATA / f"{prefix}_model_{user_id}.pkl"


if __name__ == "__main__":
    main()
