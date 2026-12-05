# Run the Block — Project Overview & Presentation Guide

**Event:** 2nd CUNY AI Innovation Challenge (Fall 2026)  
**Track & Theme:** AI Data Science Track — CUNY Health & Public Good  
**Team (BMCC — CUNY):** Mamadou Bah • Everson Alijaya • Behruz Tolibov • Luigui Sánchez Soca  
**Repository:** [EversonAlijaya/run-the-block-cunyai](https://github.com/EversonAlijaya/run-the-block-cunyai)

---

## 1. Problem Statement & Key Data Findings

Standard mapping and fitness apps optimize purely for shortest distance—treating a street at 7:00 AM the same as 9:00 PM. Across **164,633 NYPD motor vehicle crashes** and **70,520 NYC 311 streetlight complaints** (plus **NYPD outdoor violent crime complaints**):

* **Evening & Rush-Hour Surge:** Pedestrian and cyclist crashes peak at **5:00 PM**, and fatalities peak at **6:00 PM**.
* **2.3x Higher Fatality Rate After Dark:** Pedestrian and cyclist crashes occurring after real sunset result in **13.8 deaths per 1,000 crashes**, compared to **6.0 deaths per 1,000 crashes** during daylight (Dec 2024 to Dec 2026, crashes with a known time; `scripts/crashes_day_vs_night.py`).
* **Fragmented Civic Data:** Raw city portals contain `(0, 0)` coordinates, missing borough labels, and **3,205 placeholder `00:00` timestamps** that require spatial cleaning and temporal redistribution before modeling.

---

## 2. How Run the Block Works

1. **Spatial Data Warehouse (Supabase + PostGIS):**
   * Integrates NYPD motor vehicle crashes, 311 *"Street Light Condition"* complaints, NYPD outdoor violent crime complaints, NYC Parks running tracks, and OpenStreetMap street segments (currently **Manhattan and Brooklyn**).
   * Custom OSMnx walking filters preserve named avenues (`sidewalk=separate`) alongside sidewalks and crosswalks so park paths and greenways remain connected.
   * Nearest-street spatial joins match **98% of Manhattan crashes** to roadway segments (median distance **0.9 m**; Brooklyn: 99%, 0.5 m).

2. **Empirical Bayes Hourly Risk Scoring:**
   * Estimates block-level crash risk per 100 m for every hour of the day (`1.0` = an average block at that hour), pulling low-data street segments toward the citywide mean so isolated single incidents do not distort routes.
   * **Route Backtest (the headline):** routes planned only from data before Dec 2, 2025 passed **66% fewer** injury crashes per km over the following year than the shortest loops (95% range 63% to 70%; 400 routes, Manhattan and Brooklyn, 8 AM and 9 PM), for +35 m on a 5 km loop on average. Better on 358 of 400 routes. (`reports/backtest_report.md`)
   * **Holdout Check:** on 6 unseen months (Jun 3 to Dec 1, 2026), a gradient-boosting model flagged **50.3%** of block-quarters that went on to have an injury crash vs. **43.6%** for a simple "crash in the last year" rule, with the same number of flags. History alone only goes so far, and we say so. (`reports/risk_model_report.md`)

3. **After-Dark Mode & Reported Violent Crime Layer:**
   * Uses each day's real sunset calculation combined with 311 streetlight outage complaints to penalize poorly lit corridors after dark.
   * Incorporates NYPD outdoor public violent crime complaints lightly and transparently into both routing weights and map toggles.
   * Car-free park paths get a small bonus by day but none after dark, when they empty out, unless the runner ticks **Prefer parks**.

4. **Plain-English AI & Side-by-Side Comparison (`/plan` API):**
   * **Gemini (`gemini-3.6-flash`)** parses natural-language prompts (e.g., *"3-mile loop from BMCC tonight, avoid busy roads"*) into structured route parameters (with OpenAI `gpt-4.1-mini` and rule-based fallbacks) and explains route trade-offs using only computed metrics: the summary quotes real crash counts ("9 police-reported injury crashes, against 54 on the most direct loop"), never a risk score dressed up as "% fewer crashes".
   * Returns both the **lower-crash-risk loop** and the **plain shortest loop** in a few seconds on an interactive **Leaflet.js** map.

---

## 3. Data Limitations & Responsible AI Practices

* **Honest Terminology ("Lower Crash Risk", Never "Safe"):** Historical crash records, 311 reports, and reported crime data reflect where incidents and reporting occur—not complete real-time safety. Routes are always communicated as **lower crash risk** alongside exact distance trade-offs.
* **Privacy & Bias Awareness:** No suspect or victim demographic data is stored in `crime_complaints`, and reported crime weights are kept intentionally light and visible on the map because reported complaints partly reflect neighborhood policing density.
* **Schema Governance:** Shared database loaders enforce table-ownership markers (`Loaded by scripts/<loader>.py`) and Row-Level Security (RLS) so parallel team workflows never overwrite one another.

---

## 4. Team Architecture & Responsibilities

| Area | Primary Directory | Focus |
| :--- | :--- | :--- |
| **Database & Spatial Ingestion** | `scripts/`, `sql/` | Supabase PostGIS schema, OSMnx street network, spatial joins, RLS & table guards |
| **Risk Model, Router & AI Layer** | `rtb/`, `routing/`, `ai/`, `tests/` | Empirical Bayes scoring, NetworkX loop routing, `/plan` FastAPI endpoint, Gemini parser & MCP server |
| **Interactive Map Frontend** | `frontend/` | Leaflet.js map UI, crash/streetlight/crime heatmap toggles, side-by-side route rendering |
| **Documentation & Presentation** | `docs/`, Pitch Deck | Problem framing, validation metrics, ethics/limitations, pitch narrative |
