import pandas as pd
import numpy as np
from scipy.sparse import dok_matrix
import practicing.dataset as dataset
from copy import deepcopy
from practicing.nn.models import TwoTower, DataSet
import torch


def baseline(data: dataset.TrainSet, k: int) -> pd.DataFrame:
    train_data = data.ratings
    target_users = data.target_users

    popular_items = train_data["item_id"].value_counts().index  # most popular first
    seen = train_data.groupby("user_id")["item_id"].apply(set)  # items each user rated in train

    users = []
    items = []
    ratings = []

    for i, user in enumerate(target_users):
        unseen_popular = [item for item in popular_items if item not in seen[user]][:k]
        users.extend([user] * k)
        items.extend(unseen_popular)
        ratings.extend([1] * k)

    return pd.DataFrame({"user_id": users, "item_id": items, "rating": ratings})


def ease(data: dataset.TrainSet, k: int) -> pd.DataFrame:
    train_data = data.ratings
    test_users = data.target_users

    user_num = train_data["user_id"].max() + 1
    item_num = train_data["item_id"].max() + 1

    ratings_matrix = dok_matrix((user_num, item_num), dtype=np.float32)
    for _, user, item, rating in train_data[["user_id", "item_id", "rating"]].itertuples():
        ratings_matrix[user, item] = rating

    def calc_weights_matrix(ratings_matrix: dok_matrix, lambd=1000) -> np.ndarray:
        R = ratings_matrix

        P = np.linalg.inv(R.T @ R + lambd * np.eye(ratings_matrix.get_shape()[1]))
        W = -P / np.diag(P) + np.eye(P.shape[0])

        return W

    weights_matrix = calc_weights_matrix(ratings_matrix)

    assert weights_matrix.shape == (item_num, item_num)

    def calc_top_k_predictions(
        ratings_matrix: dok_matrix,
    ) -> tuple[np.ndarray, np.ndarray]:
        scores = ratings_matrix.dot(weights_matrix)
        user_scores = scores[test_users]  # type: ignore

        seen = ratings_matrix.tocsr()[test_users].toarray() > 0  # items each test user rated in train
        user_scores[seen] = -np.inf  # never recommend them: a user rates a movie only once

        top_k_preds = np.argsort(user_scores, descending=True)[:, :k].tolist()

        top_k_scores = np.sort(user_scores, descending=True)[:, :k]
        top_k_scores = top_k_scores.tolist()

        return (top_k_preds, top_k_scores)

    top_k_predictions, top_k_scores = calc_top_k_predictions(ratings_matrix)

    users = []
    items = []
    ratings = []

    for i, user in enumerate(test_users):
        users.extend([user] * k)
        items.extend(top_k_predictions[i])
        ratings.extend(top_k_scores[i])

    return pd.DataFrame({"user_id": users, "item_id": items, "rating": ratings})


def user2user_CF(data: dataset.TrainSet, k: int) -> pd.DataFrame:
    train_data = data.ratings
    test_users = data.target_users

    user_num = len(train_data["user_id"].unique())
    items_num = len(train_data["item_id"].unique())

    R = train_data.pivot(index="user_id", columns="item_id", values="rating").fillna(0)  # ratings

    R_nan = R.replace(0, np.nan)
    R_mean = R_nan.mean(axis=1)  # mean ratings per user excluding items that user didn't rate
    R_norm = R_nan.sub(R_mean, axis=0)

    def calc_similarities() -> np.ndarray:
        """
        u1, u2 - users
        i - item

        Sim(u1, u2) =  nominator / denominator

        nominator = sum(R_norm[u1][i_n] * R_norm[u2][i_n])
        denominator = sqrt( sum(R_norm[u1][i])^2 * sum(R_norm[u2][i])^2 )

        [!] skipping R_norm[i][j] == np.nan
        """
        R_arr = R_norm.to_numpy(dtype=np.float64)

        mask = ~np.isnan(R_arr)  # True where rated
        X = np.nan_to_num(R_arr)  # unrated -> 0

        # ---

        nominator = X @ X.T  # sum over co-rated items (unrated are 0, so they drop out)
        """
                  X (2×3)                 X.T (3×2)
                  A  B  C                 u1  u2
            u1 [  1  2  0 ]          A [   1   3 ]
            u2 [  3  0  4 ]          B [   2   0 ]
                                     C [   0   4 ]
                            
        [u1, u1] = 1*1 + 2*2 + 0*0 = 5
        [u1, u2] = 1*3 + 2*0 + 0*4 = 3   
        [u2, u1] = 3*1 + 0*2 + 4*0 = 3
        [u2, u2] = 3*3 + 0*0 + 4*4 = 25    
        """

        sq = (X**2) @ mask.T  # u1's squared ratings, summed over the items both u1 and u2 rated
        """
                 X ** 2                  mask.T
                  A  B  C                  u1  u2
            u1 [  1  4   0 ]          A [   1   1 ]
            u2 [  9  0  16 ]          B [   1   0 ]
                                      C [   0   1 ]
                            
            sq[u1, u2] = 1*1 + 4*0 + 0*1 =  1    
            sq[u2, u1] = 9*1 + 0*1 + 16*0 = 9  
            sq[u1, u1] = 1*1 + 4*1 + 0*0 =  5
            sq[u2, u2] = 9*1 + 0*0 + 16*1 = 25   
        """

        denom = np.sqrt(sq * sq.T)
        """
                   sq                    sq.T                  sq * sq.T
                  u1  u2                u1  u2                u1    u2
            u1 [  5   1 ]         u1 [  5   9 ]         u1 [  25     9 ]
            u2 [  9  25 ]         u2 [  1  25 ]         u2 [   9   625 ]
        """

        S = np.divide(nominator, denom, out=np.zeros_like(nominator), where=denom > 0)
        np.fill_diagonal(S, 1)  # [u1, u1] = 1

        return S

    def calc_top_k_predictions(S: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """
        u - user we predict for
        p - item
        v - neighbour: a user similar to u who rated p

        r(u, p) = R_mean[u] + nominator / denominator

        nominator = sum(Sim(u, v) * R_norm[v][p]) -> do similar users like p?
        denominator = sum(abs(Sim(u, v)))         -> essentially normalization over similarity

        [!] skipping v == u and R_norm[v][p] == np.nan
        """

        R_arr = R_norm.to_numpy(dtype=np.float64)
        mask = ~np.isnan(R_arr)  # True where rated
        np.fill_diagonal(S, 0)
        R_arr = np.nan_to_num(R_arr)  # unrated -> 0

        # ---

        nominator = S @ R_arr
        """
                S                             R
             u1    u2    u3                p1    p2
        u1 [  0    0.8  −0.2 ]        u1 [  1     0  ]
        u2 [ 0.8    0    0.5 ]        u2 [ 0.5   −1  ]
        u3 [−0.2   0.5    0  ]        u3 [  0     2  ]

        [u1, p1] = 0*1   + 0.8*0.5  + (−0.2)*0 =  0.4
        [u1, p2] = 0*0   + 0.8*(−1) + (−0.2)*2 = −1.2
        """

        denominator = np.abs(S) @ mask

        # rectify recommendations when few neighbors' ratings are taking place
        lambd = 2  # 1-5
        denominator += lambd
        """
        item A: 1 real neighbour (sim 0.3) who loved it
        
        without lam:  0.45 / 0.3       = +1.50
        with lam:     0.45 / (0.3 + 2) = +0.20

        item B: 10 real neighbours (sim 0.3 each) who liked it
        without lam:  3.0 / 3.0        = +1.00
        with lam:     3.0 / (3.0 + 2)  = +0.60
        
        A.without_lam > B.without_lam
        
        lambd is kinda of imaginary neighour who always gives the same ratings. 
        In this way it does not affect recommendations in the end of the day.
        But rectifies results with small number of neighbors
        """

        R = np.divide(nominator, denominator, out=np.zeros_like(nominator), where=denominator > 0)
        P = R_mean.to_numpy()[:, None] + R  # predicted ratings: add each user's mean to their row

        P[mask] = -np.inf  # never recommend items the user rated in train

        rows = R_norm.index.get_indexer(pd.Index(test_users))  # matrix row of each test user
        P = P[rows]

        top_k_cols = np.argsort(P, axis=1, descending=True)[:, :k]
        top_k_preds = R_norm.columns.to_numpy()[top_k_cols].tolist()
        top_k_scores = np.take_along_axis(P, top_k_cols, axis=1).tolist()

        return (top_k_preds, top_k_scores)

    S = calc_similarities()

    # shrink similarity by how many movies the two users both rated:
    # the more shared movies, the more we trust that they really have similar taste
    #
    # shared movies         trust factor           sim 1.0 becomes
    #  2                2 / (2 + 20)   ~= 0.09           0.09
    #  50               50 / (50 + 20)  ~= 0.71          0.71
    #  200              200 / (200 + 20) ~= 0.91         0.91
    #
    mask = R_norm.notna().to_numpy(dtype=np.float64)  # 1 where rated
    n_common = mask @ mask.T - 1  # n(u1, u2): items both rated. -1 just because it's more smooth version, no special explanations
    beta = 20  # how many shared movies you need before you trust a similarity
    S *= n_common / (n_common + beta)

    # filter out neighbors that aren't similar to the user
    # TODO: this is wrong. I should filter, and then cut. Instead of cut then filter (like it's done here)
    # np.fill_diagonal(S, 0)
    # k = 50  # number of the most similar neighbours to each user to keep
    # kth = -np.partition(-S, k - 1, axis=1)[:, k - 1 : k]  # k-th largest similarity per row
    # S[S < kth] = 0

    top_k_predictions, top_k_scores = calc_top_k_predictions(S)

    users = []
    items = []
    ratings = []

    for i, user in enumerate(test_users):
        users.extend([user] * k)
        items.extend(top_k_predictions[i])
        ratings.extend(top_k_scores[i])

    return pd.DataFrame({"user_id": users, "item_id": items, "rating": ratings})


def item2item_CF(data: dataset.TrainSet, k: int) -> pd.DataFrame:
    train_data = data.ratings
    test_users = data.target_users

    R = train_data.pivot(index="user_id", columns="item_id", values="rating").fillna(0)  # ratings

    R_nan = R.replace(0, np.nan)
    R_mean = R_nan.mean(axis=1)  # mean ratings per user excluding items that user didn't rate
    R = R_nan.sub(R_mean, axis=0)

    def calc_similarities() -> np.ndarray:
        """
        i - item
        u - user
        R - ratings minus each user's mean

        sim(i1, i2) = nominator / denominator

        nominator = R[u1][i1] * R[u1][i2] + R[u2][i1] * R[u2][i2]
        denominator = sqrt( R[u1][i1]^2 + R[u2][i1]^2 ) * sqrt( R[u1][i2]^2 + R[u2][i2]^2 )

        [!] only users who rated both i1 and i2
        """

        R_arr = R.to_numpy(dtype=np.float64)

        mask = ~np.isnan(R_arr)  # True where rated
        R_arr = np.nan_to_num(R_arr)  # unrated -> 0

        nominator = R_arr.T @ R_arr
        """
               R_arr.T (3×2)            R_arr (2×3)
                  u1  u2                  i1 i2 i3
            i1 [   1   3 ]           u1 [  1  2  0 ]
            i2 [   2   0 ]           u2 [  3  0  4 ]
            i3 [   0   4 ]              
            
                            
        [i1, i1] = 1*1 + 3*3 = 10
        [i1, i2] = 1*2 + 3*0 = 2   
        [i2, i1] = 2*1 + 0*3 = 2
        [i2, i2] = 2*2 + 0*0 =4
        """

        sq = (R_arr.T**2) @ mask
        """
                 R_arr.T ** 2                    mask
                  u1   u2                      i1  i2  i3      
            i1 [   1   9    ]           u1 [   1   1   0   ]
            i2 [   4   0    ]           u2 [   1   0   1   ]
            i3 [   0   16   ]
                            
            sq[i1, i1] = 1 * 1 + 9 * 1 = 10
            sq[i1, i2] = 1 * 1 + 9 * 0 = 1
            sq[i2, i1] = 4 * 1 + 0 * 1 = 4
            sq[i2, i2] = 4 * 1 + 0 * 0 = 4
        """

        denominator = np.sqrt(sq * sq.T)

        S = np.divide(nominator, denominator, out=np.zeros_like(nominator), where=denominator > 0)
        np.fill_diagonal(S, 1)  # [i1, i1] = 1

        return S

    def calc_top_k_predictions(S: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """
        u - user we predict for
        j - item we predict
        i - one of j's top-k neighbours

        r(u, j) = R_mean[u] + sum( R[u][i] * sim(j, i) ) / ( sum(|sim(j, i)|) + lambd )

        [!] i runs over j's top-k neighbours that u rated
        """
        R_arr = R.to_numpy(dtype=np.float64)

        mask = ~np.isnan(R_arr)  # True where rated
        np.fill_diagonal(S, 0)
        R_arr = np.nan_to_num(R_arr)  # unrated -> 0

        # ---
        nominator = R_arr @ S.T
        """
              R_arr (users × items)              S.T (items × items, symmetric before the cut)
               i1    i2    i3                    i1    i2    i3
        u1 [   1     0    -1  ]           i1 [   0    0.8  -0.2 ]
        u2 [  0.5   -1     0  ]           i2 [  0.8    0    0.5 ]
                                          i3 [ -0.2   0.5    0  ]

        [u1, i1] = 1*0    + 0*0.8  + (-1)*(-0.2) =  0.2
        [u1, i2] = 1*0.8  + 0*0    + (-1)*0.5    =  0.3
        [u1, i3] = 1*(-0.2) + 0*0.5 + (-1)*0     = -0.2
        [u2, i1] = 0.5*0  + (-1)*0.8 + 0*(-0.2)  = -0.8
        [u2, i2] = 0.5*0.8 + (-1)*0  + 0*0.5     =  0.4
        [u2, i3] = 0.5*(-0.2) + (-1)*0.5 + 0*0   = -0.6
        """

        denominator = mask @ np.abs(S).T  # .T: column j of S.T = row j of S = j's own top-k neighbours
        """
        S (after the cut)                     S.T
        column j = items that picked j        column j = items j picked (its own top-k)

            i1   i2   i3                          i1   i2   i3
        i1 [  0   0.9   0  ]                  i1 [  0   0.9   0  ]
        i2 [ 0.9   0    0  ]                  i2 [ 0.9   0   0.8 ]
        i3 [  0   0.8   0  ]                  i3 [  0    0    0  ]
        """

        # rectify predictions when the user rated only a few of j's neighbours
        lambd = 4  # 1-5
        denominator += lambd
        """
        item A: the user rated 1 of A's neighbours (sim 0.3), at +1.5

        without lam:  0.45 / 0.3       = +1.50
        with lam:     0.45 / (0.3 + 2) = +0.20

        item B: the user rated 10 of B's neighbours (sim 0.3 each), each at +1.0
        without lam:  3.0 / 3.0        = +1.00
        with lam:     3.0 / (3.0 + 2)  = +0.60

        A.without_lam > B.without_lam, but A.with_lam < B.with_lam

        lambd is an imaginary neighbour item that the user rated exactly at their average (0 after centring).
        It adds nothing to the nominator, only weight to the denominator, so it pulls predictions
        based on little evidence towards the user's mean. It changes the ranking: that's the point.
        """

        R_pred = np.divide(nominator, denominator, out=np.zeros_like(nominator), where=denominator > 0)
        R_pred = R_mean.to_numpy()[:, None] + R_pred  # predicted ratings: add each user's mean to their row

        R_pred[mask] = -np.inf  # never recommend items the user rated in train

        rows = R.index.get_indexer(pd.Index(test_users))  # matrix row of each test user
        P = R_pred[rows]

        top_k_cols = np.argsort(P, axis=1, descending=True)[:, :k]
        top_k_preds = R.columns.to_numpy()[top_k_cols].tolist()
        top_k_scores = np.take_along_axis(P, top_k_cols, axis=1).tolist()

        return (top_k_preds, top_k_scores)

    S = calc_similarities()

    # shrink similarity by how many users rated both movies:
    # the more users rated both movies, the more we trust that these movies are in fact similar
    #
    # shared users      trust factor            sim 1.0 becomes
    #  2                1 / (1 + 20)   ~= 0.05           0.05
    #  50               49 / (49 + 20)  ~= 0.71          0.71
    #  200              199 / (199 + 20) ~= 0.91         0.91
    #
    mask = R.notna().to_numpy(dtype=np.float64)  # 1 where rated
    n_common = mask.T @ mask - 1  # users who rated both items, minus 1
    beta = 20  # how many shared users you need before you trust a similarity
    S *= n_common / (n_common + beta)

    # # filter out neighbors that aren't similar to the item
    # TODO: this is wrong. I should filter, and then cut. Instead of cut then filter (like it's done here)
    # np.fill_diagonal(S, 0)
    # k = 50  # number of the most similar neighbours to each item to keep
    # kth = -np.partition(-S, k - 1, axis=1)[:, k - 1 : k]  # k-th largest similarity per row
    # S[S < kth] = 0

    top_k_predictions, top_k_scores = calc_top_k_predictions(S)

    users = []
    items = []
    ratings = []

    for i, user in enumerate(test_users):
        users.extend([user] * k)
        items.extend(top_k_predictions[i])
        ratings.extend(top_k_scores[i])

    return pd.DataFrame({"user_id": users, "item_id": items, "rating": ratings})


def als(
    data: dataset.TrainSet, 
     k: int,
     num_factors: int = 16, 
     alpha: int = 15, 
     epsilon: float = 10, 
     lambd: float = 100,
) -> pd.DataFrame:
    """
    Alternating Least Squares

    alpha/epsilon - hyper params for confidence calculations
    lambd - hyper param for factors calculations

    paper: https://yifanhu.net/PUB/cf.pdf
    """

    train_data = data.ratings
    test_users = data.target_users

    user_num = len(train_data["user_id"].unique())
    items_num = len(train_data["item_id"].unique())

    def loss_fn(
        C: np.ndarray,
        P: np.ndarray,
        X: np.ndarray,
        Y: np.ndarray,
        lambd: float = 0.01,
    ) -> np.float64:
        """
        C - confidences
        P - true preferences
        X - user factors
        Y - item factors
        lambd - regularization factor
        """

        P_predicted = X @ Y.T  # shape == users × items
        P_err = np.square(P - P_predicted)

        confidence_err = np.sum(C * P_err)

        regularization = lambd * (np.sum(X**2) + np.sum(Y**2))

        return confidence_err + regularization

    def calc_confidences(
        R: np.ndarray,
        alpha: np.float64 = np.float64(25),  # 10-40
        epsilon: np.float64 = np.float64(1),
    ) -> np.ndarray:
        """
        R - ratings
        alpha,epsilon - hyper params
        """
        return 1 + alpha * np.log10(1 + R / epsilon)

    def calc_user_factors(Y: np.ndarray, C: np.ndarray, P: np.ndarray, R: np.ndarray, lambd: np.float64) -> np.ndarray:
        """
        Y - item factors
        C - confidences
        P - preferences
        R - ratings
        """
        X = np.zeros((user_num, num_factors))  # user factors
        YtY = Y.T @ Y
        reg = lambd * np.eye(num_factors)  # regularization

        for u in range(user_num):
            items_idx = np.flatnonzero(R[u] > 0)  # items user interacted with
            Y_u = Y[items_idx]
            c_u = C[u, items_idx]
            p_u = P[u, items_idx]

            C_u = (c_u - 1)[:, None]  # make (n, 1) shape

            A = YtY + Y_u.T @ (C_u * Y_u) + reg
            b = Y_u.T @ (c_u * p_u)
            x = np.linalg.solve(A, b)  # find x from Ax = b; x = (A^-1)b

            X[u] = x

        return X

    def calc_item_factors(X: np.ndarray, C: np.ndarray, P: np.ndarray, R: np.ndarray, lambd: np.float64) -> np.ndarray:
        """
        X - user factors
        C - confidences
        P - preferences
        R - ratings
        """
        Y = np.zeros((items_num, num_factors))  # item factors
        XtX = X.T @ X
        reg = lambd * np.eye(num_factors)  # regularization

        for i in range(items_num):
            users_idx = np.flatnonzero(R[:, i] > 0)  # users that items had interactions with
            X_i = X[users_idx]
            c_i = C[users_idx, i]
            p_i = P[users_idx, i]

            C_i = (c_i - 1)[:, None]  # make (n, 1) shape

            A = XtX + X_i.T @ (C_i * X_i) + reg
            b = X_i.T @ (c_i * p_i)
            y = np.linalg.solve(A, b)  # find y from Ay = b; y = (A^-1)b

            Y[i] = y

        return Y

    R_df = train_data.pivot(index="user_id", columns="item_id", values="rating").fillna(0)  # ratings
    R = R_df.to_numpy()
    P = (R >= 4).astype(np.float64)  # only ratings 4+ are counter as liked
    C = calc_confidences(R, alpha=np.float64(alpha), epsilon=np.float64(epsilon))

    rng = np.random.default_rng(42)
    Y = rng.normal(0, 0.01, size=(items_num, num_factors))
    X = rng.normal(0, 0.01, size=(items_num, num_factors))  # make linter happy

    for i in range(10):
        X = calc_user_factors(Y, C, P, R, np.float64(lambd))
        Y = calc_item_factors(X, C, P, R, np.float64(lambd))
        # print(i, loss_fn(C, P, X, Y, lambd))

    user_ids = R_df.index.get_indexer(pd.Index(test_users))
    S = X[user_ids] @ Y.T  # scores
    S[R[user_ids] > 0] = -np.inf  # don't recommend what they've seen

    top_k_cols = np.argsort(S, axis=1, descending=True)[:, :k]
    top_k_predictions = R_df.columns.to_numpy()[top_k_cols].tolist()
    top_k_scores = np.take_along_axis(S, top_k_cols, axis=1).tolist()

    users = []
    items = []
    ratings = []

    for i, user in enumerate(test_users):
        users.extend([user] * k)
        items.extend(top_k_predictions[i])
        ratings.extend(top_k_scores[i])

    return pd.DataFrame({"user_id": users, "item_id": items, "rating": ratings})


def nfc(data: dataset.TrainSet,  k: int) -> pd.DataFrame:
    model = NFC(data)
    # filepath = model.train()
    # print(filepath)
    filepath = './nn/weights/2t_embedding_dim=32_hidden_dims=[64,32]_dropout=0.2_n_epochs=10_batch_size=1024_lr=0.0015_negative_ratio=6.pt'

    return model.recommend(filepath, k)


class NFC:
    """
    Neural Collaborative Filtering (Two tower)
    """

    data: dataset.TrainSet
    negative_ratio: int

    def __init__(self, data: dataset.TrainSet, negative_ratio: int = 4) -> None:
        self.data = deepcopy(data)
        self.negative_ratio = negative_ratio
        self._prepare_data()
        pass

    def _prepare_data(self) -> None:
        """
        Encode the static user and item attributes as model inputs.

        item_features - one row per film, index item_id
            <genre>      0/1, one column per genre ("Action" .. "Western"); a film can have several
            decade       int code 0..9: 1910s -> 0 .. 2000s -> 9, from the year in the title

        user_features - one row per user, index user_id
            gender       float 0/1: 1 = F, 0 = M
            age          int code 0..6 for the ML-1M age buckets:
                         under 18, 18-24, 25-34, 35-44, 45-49, 50-55, 56+
            occupation   int code 0..20
            zip_region   int 0..9, first digit of the US zip code

        Int codes are meant for embedding lookups; 0/1 columns go in as they are.
        """
        items = self.data.items
        item_features = items["genres"].str.get_dummies(sep="|")  # columns of 0/1
        year = items["title"].str.extract(r"\((\d{4})\)\s*$")[0].astype(int)  # "Toy Story (1995)" -> 1995
        item_features["decade"] = (year // 10).astype("category").cat.codes  # 1910s..2000s -> 0..9
        item_features.index = items["item_id"]

        users = self.data.users
        user_features = pd.DataFrame(
            {
                "gender": (users["gender"] == "F").astype(np.float32),
                "age": users["age"].astype("category").cat.codes,  # buckets -> 0..6
                "occupation": users["occupation"],  # already 0..20
                "zip_region": users["zip_code"].str[0].astype(int),  # first digit, 0..9
            }
        )
        user_features.index = users["user_id"]

        self.data = dataset.TrainSet(
            users=user_features,
            ratings=self.data.ratings,
            items=item_features,
            target_users=self.data.target_users,
        )

    def train(self) -> str:
        # model = TwoTower(
        #     embedding_dim=128,
        #     hidden_dims=[128, 64],
        #     dropout=0.25,
        # )
        
        # model.train_nn(
        #     self.data,
        #     n_epochs=10,
        #     lr=0.0015,
        #     negative_ratio=8,
        #     )
        # path = model.save()  
        
        # get pretrained model
        path = './nn/weights/2t_embedding_dim=32_hidden_dims=[64,32]_dropout=0.2_n_epochs=10_batch_size=1024_lr=0.0015_negative_ratio=6.pt'      
        model = TwoTower.load(path, self.data)
        print(model.model_config)
        
        return path

    def recommend(self, filepath: str,  k: int) -> pd.DataFrame:
        model = TwoTower.load(filepath, self.data)
        
        dataset = DataSet(self.data, negative_ratio=0)
        
        dataset._prepare_user_features(self.data.users)
        dataset._prepare_item_features(self.data.items)
        
        uf = dataset.user_features
        itf = dataset.item_features
        
        with torch.no_grad():
            U = model._encode_users(uf["gender"], uf["age"], uf["occupation"], uf["zip_region"], torch.arange(dataset.n_users))
            I = model._encode_items(itf["genre"], itf["decade"], torch.arange(dataset.n_items))
            scores = U @ I.T                                                    


        # don't recommend items that user have seen in train
        r = self.data.ratings
        rows = torch.from_numpy(self.data.users.index.get_indexer(pd.Index(r["user_id"])))
        cols = torch.from_numpy(self.data.items.index.get_indexer(pd.Index(r["item_id"])))
        scores[rows, cols] = -torch.inf          # every train rating, of every user
        
        # get top k predictions
        target_pos = self.data.users.index.get_indexer(pd.Index(self.data.target_users)) # row number in scores of each target_user
        top_scores, top_pos = torch.topk(scores[target_pos], k=k, dim=1)        # (n_target, k), sorted

        item_ids = self.data.items.index.to_numpy()[top_pos.numpy()]            # positions -> item_id
        return pd.DataFrame({
            "user_id": np.repeat(self.data.target_users, k),
            "item_id": item_ids.ravel(),
            "rating": top_scores.numpy().ravel(),
        })



def _empty_prediction() -> pd.DataFrame:
    return pd.DataFrame({"user_id": [], "item_id": [], "rating": []})
