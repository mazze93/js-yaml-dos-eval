---
title: "arXiv submission notes: js-yaml merge-key DoS eval paper"
version: 0.1.1
date: 2026-12-05
changes: byline decided (Mazze LeCzzare) and ORCID added; endorsement findings unchanged from 0.1.0
status: notes for Mazze; nothing submitted, nobody contacted
applies_to: js-yaml-merge-dos-eval_v0.1.1_2026-12-05.tex
provenance: written by Claude (ai-research channel, paper thread) from arXiv's endorsement help page and the arXiv blog post of 2026-01-21, both read 2026-12-04; author lists from alphaXiv abstract pages read 2026-12-04
tags: [js-yaml-eval, arxiv, endorsement]
---

# arXiv submission notes

## Endorsement: you will need a personal one

Read on arXiv's endorsement help page and its blog post "Attention Authors: updated endorsement policy" (21 January 2026):

- Since 21 January 2026, an institutional email alone no longer endorses a new submitter, in any section.
- Automatic endorsement needs **both** an institutional email **and** a claimed paper already on arXiv in the same endorsement domain. For cs.CR that domain is all of `cs`.
- Anyone else needs a **personal endorsement** from an established arXiv author in that domain. arXiv staff can't waive this or endorse anyone.
- An endorser qualifies by having authored enough papers in the domain, counting only papers submitted between three months and five years ago.
- One positive endorsement per endorsement category is enough.

As an independent researcher with no cs paper on arXiv, you're on the personal-endorsement path. Claiming older papers wouldn't help unless they are in `cs`. Your neuroscience work probably isn't, but that's yours to check.

### How arXiv says to do it

1. Make an arXiv account and start a new submission in cs.CR. arXiv emails you an endorsement request with a link and code.
2. On the abstract page of a recent cited paper, the link "Which authors of this paper are endorsers?" shows who qualifies.
3. Send the request to one qualifying person at a time. arXiv says mass-emailing endorsers, or emailing the same person again and again, is inappropriate. You may attach your ORCID, the draft, or the repo.
4. arXiv prefers someone who knows you and works in the area.

## Possible endorsers from the paper's own citations

I can't open arxiv.org from here, so I couldn't check who is actually an endorser. Use the "Which authors of this paper are endorsers?" link before writing to anyone. Contacting people is yours to do.

Papers inside the five-year window (counted for endorsement):

| Cited paper | arXiv id | Submitted | Authors shown (alphaXiv, partial) | Fit |
|---|---|---|---|---|
| 3CB, Catastrophic Cyber Capabilities Benchmark | 2410.09114 | 2024 | Andrey Anurin, Jonathan Ng, Kibo Schaffer, Jason Schreiber, Esben Kran (Apart Research) | Closest in scope: LLM offensive-cyber evals. Apart Research works with independent researchers. |
| Cybench | 2408.08926 | 2024 | Andy K. Zhang, Neil Perry, Riya Dulepet, Joey Ji, Celeste Menders, Justin W. Lin, Eliot Jones, Dan Boneh, Daniel E. Ho, and others (Stanford) | Close in scope: LLM cyber capability evals. |
| CyberSecEval 3 | 2408.01605 | 2024 | Shengye Wan, Cyrus Nikolaidis, Daniel Song, David Molnar, James Crnkovich, Joshua Saxe, and others (Meta) | LLM cyber risk evals. |
| CyberSecEval | 2312.04724 | 2023 | Manish Bhatt, Sahana Chennabasappa, Cyrus Nikolaidis, Shengye Wan, Ivan Evtimov, Joshua Saxe, and others (Meta) | Same group as above. |

Older cited papers, outside the window. These authors may still qualify through newer work, but these papers don't count:

- SlowFuzz, 1708.08437 (2017): Theofilos Petsios, Jason Zhao, Angelos D. Keromytis, Suman Jana. Closest on algorithmic-complexity DoS.
- HotFuzz, 2002.03416 (2020): William Blair, Andrea Mambretti, Sajjad Arshad, Michael Weissbacher, William Robertson, Engin Kirda.

Not on arXiv: Crosby and Wallach (USENIX Security 2003) and Inspect AI.

My suggestion: start with someone who knows your work. Among the citations, 3CB (Apart Research) and Cybench are the closest in scope. Only write to people the endorser link confirms.

## Category

cs.CR (Cryptography and Security) as primary, cross-listed to cs.LG. Both are in the `cs` endorsement domain.

## Byline and metadata (decided 2026-12-05)

- Byline: **Mazze LeCzzare**, with no surname after it. This is your choice of 2026-12-05.
- arXiv metadata: forename `Mazze`, surname `LeCzzare`. Use the same split on the arXiv account, so the author listing matches the paper.
- ORCID iD: 0009-0005-9661-4780 (https://orcid.org/0009-0005-9661-4780), the one linked from your GitHub profile. It is on the paper's title block and ties this paper to your work published under your other names. Adding it to your arXiv account too should keep the listings connected; I haven't checked arXiv's account page for that option today.

## Still open before posting

- Results section: waits on the two model runs.
- Compile the LaTeX once on a machine with TeX (not done here).

## Checks recorded for the paper's references (2026-12-04)

First authors in the bibliography match the alphaXiv abstract pages: Zhang (Cybench), Bhatt (CyberSecEval), Wan (CyberSecEval 3), Anurin (3CB), Petsios (SlowFuzz), Blair (HotFuzz). Crosby and Wallach 2003 is still from memory.
