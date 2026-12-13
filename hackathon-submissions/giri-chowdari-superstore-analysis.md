# Avaloka Engineering Intern Hackathon — Submission

**Author:** Giri Chowdari Vemana (GitHub: GiriCHOWDARI)
**Date:** 13 Dec 2026

## Dataset

**Sample Superstore** — a well-known retail/e-commerce transactions dataset: 9,994 orders across 21 columns (order/ship dates, customer, region, product category/sub-category, sales, quantity, discount, profit).
Source: https://huggingface.co/datasets/Vidulaae/sales-analysis/blob/main/Sample%20-%20Superstore.csv

I picked this dataset because it has enough structure (time, geography, categories, a profit/discount relationship) to exercise Avaloka's auto-profiling, auto-insights, and ad-hoc agentic analysis in one pass.

## How I used Avaloka

1. Uploaded the CSV at app.avaloka.ai. Avaloka auto-profiled it correctly as **Retail/E-commerce**, 9,994 rows x 21 columns, data readiness score **88/100**.
2. 2. Ran **Auto Insights**, then asked two follow-up questions in the chat-driven agent flow:
   3.    - *"Detect outlier orders with extreme profit loss."*
         -    - *"Compare sales and profit performance across regions and customer segments, and identify the top-selling product sub-categories."*
          
              - ## The question I asked Avaloka
          
              - > "Detect outlier orders with extreme profit loss" and "Compare sales and profit performance across regions and customer segments, and identify the top-selling product sub-categories."
                >
                > ## What Avaloka found
                >
                > - **Discounting is eroding margin.** Profit falls as discount rises; the top discount tier (~0.7) is a net loss overall (-40,075), while undiscounted orders are the most profitable tier (+320,988).
                > - - **278 of 9,994 orders are loss-making outliers** — the worst being order `CA-2016-108196` at **-6,892.37** profit, followed by `US-2017-168116` at **-3,825.34**.
                >   - - **Category mix:** Technology drives 50.8% of profit, Office Supplies 42.8%, Furniture only 6.4% despite non-trivial sales volume.
                >     - - **Sub-category economics vary sharply:** Phones ($330k sales) and Chairs ($328k) lead revenue, but Copiers have the *best margin* ($149.5k sales → $55.6k profit). **Tables (-$17.7k) and Bookcases (-$3.5k) are net loss-making sub-categories** despite real sales volume — a concrete place to fix pricing/discount policy.
                >       - - **Data-quality flags Avaloka surfaced on its own:** a constant `Country` column (no analytical value), potential duplicate Order IDs (one order can span multiple line items), and outlier sales values — all correctly identified without me prompting for them.
                >        
                >         - ## Supplementary breakdown (Region / Segment)
                >        
                >         - Avaloka's own region/segment query hit an intermittent "couldn't read the selected dataset" error on retry (noted below), so I cross-checked the same aggregation locally in Python against the same CSV:
                >        
                >         - | Region  | Sales       | Profit     | Margin | Orders |
                >         - |---------|------------:|-----------:|-------:|-------:|
                > | West    | 725,457.82  | 108,418.45 | 14.9%  | 3,203  |
                > | East    | 678,781.24  | 91,522.78  | 13.5%  | 2,848  |
                > | Central | 501,239.89  | 39,706.36  | 7.9%   | 2,323  |
                > | South   | 391,721.91  | 46,749.43  | 11.9%  | 1,620  |
                >
                > | Segment     | Sales        | Profit     | Margin | Orders |
                > |-------------|-------------:|-----------:|-------:|-------:|
                > | Consumer    | 1,161,401.34 | 134,119.21 | 11.5%  | 5,191  |
                > | Corporate   | 706,146.37   | 91,979.13  | 13.0%  | 3,020  |
                > | Home Office | 429,653.15   | 60,298.68  | 14.0%  | 1,783  |
                >
                > Central region has the weakest margin (7.9%) despite the second-highest order count — worth investigating discount practices specific to that region.
                >
                > ## What broke / was confusing
                >
                > - The free-tier login is a magic link (no password) — smooth, but the link expires in 15 minutes, so timing matters if you're multitasking.
                > - - A compound natural-language query ("break down by Region and by Segment as two tables") intermittently failed with *"I couldn't read the selected dataset for this analysis"*, even right after a successful, more complex query had run fine. Simpler, single-column follow-ups sometimes hit the same error while others succeeded — it felt like a transient backend/read issue rather than something about my query phrasing.
                >   - - It wasn't obvious from the UI alone how to export the full set of Auto Insights as a single report/PDF; I pulled the figures from the Overview/Stack panes and the chat answers directly.
                >    
                >     - ## Takeaway
                >    
                >     - Avaloka correctly auto-profiled the dataset, surfaced genuine, non-obvious data-quality issues unprompted, and — when asked — ran real executed analyses (not just canned insights): outlier detection with specific order IDs and loss amounts, and a sub-category profitability breakdown that flags two money-losing product lines. That combination (auto profiling + agentic, code-executed follow-up analysis) is the most compelling part of the tool.
                >     - 
