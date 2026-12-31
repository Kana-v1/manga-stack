import pandas as pd
import numpy as np
import practicing.dataset as dataset


def apply_diversity(
    recs: pd.DataFrame,
    all_items: pd.DataFrame,
    k=10,
    lambda_param=0.5,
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

    items_data: dict[int, set[str]] = {int(item_id): set(genres.split("|")) for item_id, genres in zip(all_items["item_id"], all_items["genres"])}

    user_candidates: dict[int, dict[int, float]] = {int(user_id): dict(zip(items["item_id"], items["rating"])) for user_id, items in recs.groupby("user_id")}  # type: ignore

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
    recs: dict[int, float],  # {item_id: rating}
    items_data: dict[int, set[str]],  # {item_id: <item_genres>}
    k: int,
    lambd: float,
) -> tuple[list, list]:
    idx_to_id: dict[int, int] = dict()

    scores = np.ones(len(recs), dtype=float)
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

        best_mmr_score = -float("inf")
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


class Bandit:
    n_arms: int  # number of top items to use as bandit arms
    arms: list[int] # list of item ids. TODO: for the case when there are few users we can use different rec algorithms as arms
    
    successes: dict[int, int] # item_id per # of succeeses
    failures: dict[int, int] # item_id per # of failures

    def __init__(self, k: int) -> None:
        self.n_arms = k
        
        self.successes = dict()
        self.failures = dict()
        
    def simulate(self, data: dataset.TrainSet, n_rounds = 10**6) -> None:
        """
        Essentially train bandit
        
        Parameters:
            `data` - dataset rec sys is being trained on
            `n_rounds` - number of artifial picks (recommendations)
        """
        
        train_data, test_data = dataset.split_train(data)
        
        self.arms = self._select_arms(train_data)
        
        user_items = test_data.ratings.groupby("user_id")["item_id"].agg(set).to_dict()
        
        users = test_data.ratings["user_id"].unique().tolist()
        
        # emulate n_rounds requests for recommendation from random users
        for _ in range(n_rounds):
            user_id = users[np.random.randint(len(users))]
            item_id = self.select([user_id])[user_id]
            
            # regret is calculated in the apply function (the obsolete one). Here it's not needed
            reward = self._get_reward(user_items, item_id, user_id)
            self.update(item_id, reward)
                        
            
    def select(self, user_ids: list[int]) -> dict[int, int]:
        """
        Select items for users 
        
        Returns map user_id -> item_id
        """
        
        res = dict()
        
        for user_id in user_ids:
            item_id = self._select_arm()
            res[user_id] = item_id
            
        return res
    
    def update(self, item_id: int, reward: int) -> None:
        if reward > 0:
            self.successes[item_id] += 1
        else:
            self.failures[item_id] += 1

    def _apply_obsolete(
        self,
        train_data: dataset.TrainSet,
        test_data: dataset.TrainSet,
    ) -> list[float]:
        arms = self._select_arms(train_data)
        
        gt_probs = self._calc_true_probability(arms, test_data)
        best_item_prob = 0
        for prob in gt_probs.values():
            best_item_prob = max(best_item_prob, prob)

        train_user_items = test_data.ratings.groupby("user_id")["item_id"].agg(set).to_dict()
        
        successes = dict()
        failures = dict()
        for item_id in arms:
            successes[item_id] = 0
            failures[item_id] = 0
        
        # run simulation loop
        users = test_data.ratings["user_id"].unique().tolist()
        regrets = []
        rewards = []
        
        n_rounds = 10**6
        for _ in range(n_rounds):
            user_id = users[np.random.randint(len(users))]
            item_id = self._select_arm(successes, failures) # type: ignore
            
            regret = best_item_prob - gt_probs[item_id]
            reward = self._get_reward(train_user_items, item_id, user_id)
            
            regrets.append(regret)
            rewards.append(reward)
            
            if reward == 1:
                successes[item_id] += 1
            else:
                failures[item_id] += 1  
                
        return regrets
            

    def _select_arms(self, test_data: dataset.TrainSet) -> list[int]:
        """
        Select most popular item ids as arms
        """

        items_popularity = test_data.ratings["item_id"].value_counts()

        # take n_arms most popular items as arms
        return items_popularity.head(self.n_arms).index.tolist()

    def _calc_true_probability(
        self,
        arms: list[int],
        test_data: dataset.TrainSet,
    ) -> dict:
        """
        Calculate true (so the one that bandit is not aware of) item interaction probability to calc regret
        
        Params:
            `arms` - list of item ids that are bandit arms
        """
        items_popularity = test_data.ratings["item_id"].value_counts()
        n_users = test_data.ratings["user_id"].nunique()

        return (items_popularity.reindex(arms, fill_value=0) / n_users).to_dict()  # {item_id: probability}

    def _get_reward(
        self,
        train_user_items: dict,
        arm_item_id: int,
        user_id: int,
    ) -> int:
        """
        Calc reward for the case when 'arm_item_id' is shown to 'user_id'

        `train_user_items` - dict of user id to the list of item ids that this user interacted with
        """

        if user_id not in train_user_items:
            return 0

        items = train_user_items[user_id]

        return int(arm_item_id in items)

    def _select_arm(self) -> int:
        """
        Select arm using Bayessian theorem

        Params:
            `successes` - item_id per # of succeeses
            `failures` - item_id per # of failures
        """

        iidx_to_iid = dict()

        alphas = []
        betas = []

        idx = 0
        for uid, n_suc in self.successes.items():
            # beta distribution formula is x^(alpha-1) * (1-x)^(beta-1). So we have to start from 1
            alpha = n_suc + 1 
            beta = self.failures[uid] + 1
            
            alphas.append(alpha)
            betas.append(beta)
            
            iidx_to_iid[idx] = uid
            idx += 1
        
        
        samples = np.random.beta(alphas, betas)
        
        winner = int(np.argmax(samples))
        return iidx_to_iid[winner]
