# Public datasets a skill may name

Only datasets whose hosting page states a permissive licence are listed; the
licence was read from the page on 2026-11-29 (see the check log in the PR).
A SKILL.md `dataset.public` entry must use one of these rows verbatim (name, url, spdx, attribution). The
datasets are **not** downloaded by any test; they are where a reader can try a
skill on real data, with attribution as the licence requires.

| name | url | spdx | attribution |
|---|---|---|---|
| UCI Online Retail II | https://archive.ics.uci.edu/dataset/502/online+retail+ii | CC-BY-4.0 | Chen, D. (2019). Online Retail II. UCI Machine Learning Repository. doi:10.24432/C5CG6D |
| UCI Online Retail | https://archive.ics.uci.edu/dataset/352/online+retail | CC-BY-4.0 | Chen, D. (2015). Online Retail. UCI Machine Learning Repository. doi:10.24432/C5BW33 |
| UCI Bank Marketing | https://archive.ics.uci.edu/dataset/222/bank+marketing | CC-BY-4.0 | Moro, S., Rita, P. & Cortez, P. (2014). Bank Marketing. UCI Machine Learning Repository. doi:10.24432/C5K306 |
| UCI Adult | https://archive.ics.uci.edu/dataset/2/adult | CC-BY-4.0 | Becker, B. & Kohavi, R. (1996). Adult. UCI Machine Learning Repository. doi:10.24432/C5XW20 |
| UCI Statlog German Credit | https://archive.ics.uci.edu/dataset/144/statlog+german+credit+data | CC-BY-4.0 | Hofmann, H. (1994). Statlog (German Credit Data). UCI Machine Learning Repository. doi:10.24432/C5NC77 |
| UCI Default of Credit Card Clients | https://archive.ics.uci.edu/dataset/350/default+of+credit+card+clients | CC-BY-4.0 | Yeh, I-C. (2009). Default of Credit Card Clients. UCI Machine Learning Repository. doi:10.24432/C55S3H |
| UCI Bike Sharing | https://archive.ics.uci.edu/dataset/275/bike+sharing+dataset | CC-BY-4.0 | Fanaee-T, H. (2013). Bike Sharing. UCI Machine Learning Repository. doi:10.24432/C5W894 |
| UCI Online Shoppers Purchasing Intention | https://archive.ics.uci.edu/dataset/468/online+shoppers+purchasing+intention+dataset | CC-BY-4.0 | Sakar, C. & Kastro, Y. (2018). Online Shoppers Purchasing Intention Dataset. UCI Machine Learning Repository. doi:10.24432/C5F88Q |
| UCI AI4I 2020 Predictive Maintenance | https://archive.ics.uci.edu/dataset/601/ai4i+2020+predictive+maintenance+dataset | CC-BY-4.0 | AI4I 2020 Predictive Maintenance Dataset (2020). UCI Machine Learning Repository. doi:10.24432/C5HS5C |
| UCI Diabetes 130-US Hospitals | https://archive.ics.uci.edu/dataset/296/diabetes+130-us+hospitals+for+years+1999-2008 | CC-BY-4.0 | Clore, J., Cios, K., DeShazo, J. & Strack, B. (2014). Diabetes 130-US Hospitals for Years 1999-2008. UCI Machine Learning Repository. doi:10.24432/C5230J |
| UCI Wholesale Customers | https://archive.ics.uci.edu/dataset/292/wholesale+customers | CC-BY-4.0 | Cardoso, M. (2013). Wholesale customers. UCI Machine Learning Repository. doi:10.24432/C5030X |
| UCI Household Electric Power Consumption | https://archive.ics.uci.edu/dataset/235/individual+household+electric+power+consumption | CC-BY-4.0 | Hebrail, G. & Berard, A. (2006). Individual Household Electric Power Consumption. UCI Machine Learning Repository. doi:10.24432/C58K54 |
| UCI Steel Plates Faults | https://archive.ics.uci.edu/dataset/198/steel+plates+faults | CC-BY-4.0 | Buscema, M., Terzi, S. & Tastle, W. (2010). Steel Plates Faults. UCI Machine Learning Repository. doi:10.24432/C5J88N |
| UCI SECOM | https://archive.ics.uci.edu/dataset/179/secom | CC-BY-4.0 | McCann, M. & Johnston, A. (2008). SECOM. UCI Machine Learning Repository. doi:10.24432/C54305 |
| US Bureau of Labor Statistics | https://www.bls.gov/data/ | LicenseRef-US-Government-Public-Domain | U.S. Bureau of Labor Statistics, public-domain data; cite BLS as the source |

Checked and **not** listed (not permissive or licence not stated on the page):
UCI Air Quality (research-only clause in the description), NYC TLC trip records,
FRED (terms of use, not an open licence), Criteo attribution (CC-BY-NC-SA-4.0),
NOAA GHCN-Daily (no licence stated), scikit-learn California housing (no dataset
licence stated), and every Kaggle-hosted set (licence field not readable without
login: Lending Club, IBM HR attrition, Instacart, M5, Olist, Superstore, Telco churn).
