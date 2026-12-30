import recommend as rec
import dataset
import pandas as pd
from pathlib import Path
import diversity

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
    # recommend for specific users (since only one user is currently using server)
    user_id = 3857  # TODO: change to the proper my id(probably need to inject data from sowayomi into the dataset)

    # offline(user_id)

    items = online(user_id, 10, 0.15, 0.02)
    print(items)


def offline(user_id: int):
    """
    Train model
    """

    # recommend for specific users (since only one user is currently using server)
    user_id = 3857  # TODO: change to the proper my id(probably need to inject data from sowayomi into the dataset)

    items, interactions = dataset.load()

    Sim = rec.i2i_similarity(interactions)
    simed_item_ids = Sim.index  # item ids that are presented in the Similarity matrix

    C_all = rec.content_score(items, interactions, user_id)
    C = C_all[simed_item_ids]  # filter out by item_id since Sim contains only "active" items (so Sim matrix fits into the memory)

    all_reads = interactions[(interactions.chapters_read > 0)]
    user_reads = all_reads[interactions.user_id == user_id].item_id.tolist()  # items that user's read
    user_unread = simed_item_ids.difference(user_reads)

    user_Sim = Sim.loc[simed_item_ids.intersection(user_reads)]  # items that are similar to the ones user's read
    user_Sim = user_Sim.sum()  # how much does each particular item is similar to all the items user's reading

    user_Sim = user_Sim[user_unread].rank(pct=True)
    C = C[user_unread].rank(pct=True)
    n_readers = all_reads.groupby("item_id").size()[user_unread]  # one number per item

    model = pd.DataFrame(
        {
            "similarity_score": user_Sim,
            "content_score": C,
            "n_readers": n_readers,
        }
    )
    model.to_pickle(_model_path(user_id))
    
    # store some scores for the items that are not included into the similarity scores. So we can recommend them in the exploration slot
    C_unknown = C_all.drop(simed_item_ids).drop(user_reads, errors="ignore").nlargest(100)
    C_unknown.to_pickle(_model_path(user_id, prefix='unknown_scores'))


def online(
    user_id: int,
    k: int,
    gamma: float,
    sigma: float,
) -> dataset.Items:
    """
    Use pretrained model
    
    Params:
        user_id - user id to get recommendations for
        k - number of items to return
        gamma - hyper param that defines penalization for item popularity. Usually [0.1; 0.2]
        sigma - hyper param that defines noise addition to the final score. Usually [0.02; 0.05]
    """

    items, _ = dataset.load()
    model = pd.read_pickle(_model_path(user_id))

    n_readers = model["n_readers"]
    C = model["content_score"]
    S = model["similarity_score"]

    # the more users have read specific title - the more weight it's similarity have for recommendations
    alpha = n_readers / (n_readers + 100)
    S = alpha * S + (1 - alpha) * C

    # apply exploration stuff so that recSys does not always returns the same items
    S = diversity.apply_popularity_penalty(S, n_readers, gamma)
    S = diversity.add_exploration_noise(S, alpha, sigma)

    top = S.nlargest(k - 1)
    
    C_unknown = pd.read_pickle(_model_path(user_id, prefix='unknown_scores'))
    ids = top.index.append(C_unknown.sample(1).index)
    
    result = items.set_index("item_id").loc[ids, ["title", "type", "genres"]]
    result["sim_score"] = top

    return result


def _model_path(user_id: int, prefix: str='') -> Path:
    return dataset.DATA / f"{prefix}_model_{user_id}.pkl"


main()
