import recommend as rec
import dataset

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
    my_id = 3857 # TODO: change to the proper my id(probably need to inject data from sowayomi into the dataset)
    
    items, interactions = dataset.load()
        
    Sim = rec.i2i_similarity(interactions)
    C = rec.content_score(items, interactions, my_id)
    
    
    n_readers = interactions[interactions.chapters_read > 0].groupby("item_id")["user_id"].transform("size")
    
    print(Sim.shape)
    print(C[Sim.index].shape)
    # alph = n_readers / (n_readers + 100) # control the weight of similarity and content score
    # S = alph * Sim + (1 - alph) * C
    
    # print(S)
    
main()