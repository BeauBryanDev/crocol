# How well does Crocol find the right evidence?

*Offline retrieval evaluation, 28 December 2026: 60 expert-reviewed questions, 7 retrieval configurations, no LLM judge.*

Crocol answers scientific questions about the Magdalena river and the geology of its basin, and cites its sources. An answer can only be as good as the passages behind it, so this evaluation tests that foundation: **does Crocol find the right passage, and does it rank it first?**

## Results at a glance

With the production retrieval pipeline:

- **For 80 % of the questions (48 of 60), the very first passage is a correct one.**
- **For 87 % (52 of 60), a correct passage is in the top 5.**
- **MRR@10 is 0.833**, against 0.457 for plain vector search on the same questions.
- On river questions, a correct passage is in the top 5 for **19 of 20**.
- Of the 89 passages the questions need, **72 (81 %) reach the step that selects evidence** for the answer.

![MRR@10 by configuration](figures/mrr_by_config.png)

## The questions: a geologist in the loop

A benchmark is only worth as much as its questions, so this is where most of the human effort went.

A first set of 75 questions, drafted from randomly sampled passages, was **thrown away**: it read like trivia. The set was rebuilt by hand during a full morning of work, with a geologist choosing and reviewing questions against the corpus. This time the technical problem came first and the evidence second.

Of the final 60 questions, 15 were written by the project's human team. An AI coding assistant proposed the other 45 from topics searched in the corpus, and a person approved, reworded or rejected every one.

**Every question had to meet these rules:**

- It asks what a specialist would ask: mechanisms, comparisons, cause and effect. No trivia.
- Every fact it asks for is backed by a **word-for-word quote** from the corpus. A script checks each quote.
- A "why" question needs a quote that states the reason.
- A multi-hop question needs at least two different passages. A conflict question needs two documents that disagree.
- Questions were **frozen before any retrieval run**, and none was dropped because Crocol missed it.

| | |
|---|---|
| Scope | 40 geology and petroleum, 20 river |
| Type | 26 mechanism, 16 comparison, 8 factual, 8 multi-hop, 2 conflict |
| Language | 54 Spanish, 6 English |
| Evidence | 89 needed passages; with accepted alternatives, 122 passages from 42 documents |

Topics run from oil migration, overpressure, fracture networks and CO2 storage to sediment load, dams, floodplain wetlands and metal mobility. The frozen set is public in [`gold/questions.jsonl`](gold/questions.jsonl), as questions and passage ids without corpus text.

## How it was measured

Each configuration adds one part of the system, so the gain from that part can be seen.

| Config | Retrieval |
|---|---|
| A | Dense vectors only (OpenAI `text-embedding-3-large`, exact cosine) |
| B | BM25 keywords only |
| C | A and B combined with Reciprocal Rank Fusion |
| D | C, plus query variants from Crocol's analyzer and a cap of 6 passages per document |
| E | D, plus passages linked in the knowledge graph |
| **F** | **E, plus Cohere rerank and the final cut to 16 passages: the production pipeline** |

A seventh configuration, C1, repeats C with an older fusion rule that kept only passages found by both searches.

- **No LLM judge.** Correct passages are fixed in advance and the scores are plain arithmetic, so anyone can recompute them.
- **Failures are never hidden.** A service error or a reranker timeout makes a result invalid, and it is run again, never scored. The final run has 0 invalid results.
- **Uncertainty is reported.** Intervals are 95 % bootstrap intervals. The four main comparisons were chosen before the run and use a paired permutation test with Holm correction.

## Results

| Config | MRR@10 | 95 % interval | Hit@1 | Hit@5 | Hit@16 | Recall@5 | Recall@16 | Precision@5 |
|---|---|---|---|---|---|---|---|---|
| A: dense | 0.457 | 0.360–0.558 | 0.300 | 0.650 | 0.867 | 0.586 | 0.803 | 0.193 |
| B: BM25 | 0.599 | 0.495–0.703 | 0.483 | 0.750 | 0.900 | 0.678 | 0.875 | 0.213 |
| C: fused | 0.606 | 0.503–0.708 | 0.483 | 0.783 | **0.900** | 0.753 | **0.883** | 0.240 |
| D: + variants | 0.563 | 0.460–0.671 | 0.450 | 0.767 | 0.867 | 0.703 | 0.814 | 0.213 |
| E: + graph | 0.567 | 0.463–0.674 | 0.450 | 0.733 | 0.850 | 0.686 | 0.800 | 0.210 |
| **F: production** | **0.833** | **0.742–0.917** | **0.800** | **0.867** | 0.883 | **0.808** | 0.831 | **0.247** |

*MRR@10* rewards placing the first correct passage high. *Hit@K* is the share of questions with a correct passage in the top K. *Recall@K* is the share of the needed passages found. *Precision@K* is the share of the top K that is correct.

Precision@5 needs context: most questions have only one or two correct passages, so **the highest possible average here is 0.407, not 1**.

![Hit rate by K](figures/hit_rate_by_k.png)

### Which parts earn their place?

| Comparison | MRR@10 change | 95 % interval | p (Holm) | Reading |
|---|---|---|---|---|
| Rerank (F vs E) | **+0.267** | +0.172 to +0.359 | 0.0004 | Clear gain |
| Fusion vs dense (C vs A) | **+0.149** | +0.060 to +0.236 | 0.005 | Clear gain |
| Fusion vs BM25 (C vs B) | +0.007 | −0.071 to +0.083 | 0.86 | Not resolved |
| Query variants and cap (D vs C) | −0.043 | −0.110 to +0.021 | 0.44 | Not resolved |

- **The reranker is the strongest component.** It lifts the first-place hit rate from 45 % to 80 %.
- **Hybrid search is a sound choice.** Combining keywords and vectors clearly beats vectors alone, and gives the best recall of all configurations.
- **Query variants and the graph show no measurable gain on this test.** The graph also gives the writer facts and relations that do not come from a passage, and this test does not credit those.
- **C1 scored the same as C on every metric**, so the choice of fusion rule did not matter for these questions.

### River and geology

| Production pipeline | Questions | MRR@10 | Correct passage in top 5 |
|---|---|---|---|
| River | 20 | 0.96 | 19 of 20 |
| Geology and petroleum | 40 | 0.77 | 33 of 40 |

Geology is the harder scope: more documents, more tables, and many theses that describe the same formations in similar words. These splits are descriptive, not tested.

### Where passages are lost

![Where passages are lost](figures/funnel.png)

Of the 17 passages lost, 9 were removed by the limits on passages per document. Those limits keep one book from filling the evidence, and they cost some recall. Only 5 were never found by the search, and none lost its place to the reranker.

## Limits

- **It measures retrieval, not answers.** Whether the final text is correct and well cited is not scored here. In the application, a separate step checks the claims against the evidence.
- **It covers the direct path.** For 48 of the 60 questions, Crocol's analyzer would have chosen research mode, which splits the question into sub-questions before searching. That mode was not measured.
- **Sixty questions settle only large differences**, of about 20 points. "Not resolved" does not mean "equal".
- **The questions were written from the corpus**, mostly in Spanish. That can favour keyword search, and says little about questions the corpus cannot answer. Only 6 questions are in English.
- **Only labelled passages count.** Another passage that answers the question in other words is scored as a miss. When any passage on the same pages counts, the top-5 hit rate rises from 87 % to 92 %.
- **The river questions lean on one book** (Jiménez-Segura & Lasso, 2020), used by 11 of the 20, because the river corpus has only 13 documents.
- **The reranker is an outside service.** It timed out 4 times during the run. Those results were repeated here, but live, Crocol would fall back to the order before reranking.

## What comes next

1. Test looser limits per document. A fair test needs new questions, because tuning on these 60 would inflate the score.
2. Evaluate research mode, which many expert questions trigger.
3. Add more English questions, more river sources and questions the corpus cannot answer.

## Reproduce it

The scores behind this page are in [`results/scores.json`](results/scores.json). It also records the models, the index checksums and a hash of the code. Recomputing the metrics needs the saved run, and a new run needs the private corpus index and the service keys.

```bash
PYTHONPATH=. magdalena/bin/python -m eval.run_eval collect        # shows the plan, sends nothing
PYTHONPATH=. magdalena/bin/python -m eval.run_eval collect --yes  # calls the services
PYTHONPATH=. magdalena/bin/python -m eval.run_eval score          # no network
python eval/plot_figures.py                                       # figures, needs matplotlib
```
