# NBA Prediction Project

## Project Summary

This repository is an end-to-end NBA prediction engine that covers raw data ingestion, feature engineering, model training, evaluation, and deployment. The core objective is team win probability prediction with a foundation for future player-level regression modeling, fatigue/travel effects, and market-aware inference.

The implementation includes:
- NBA game ingestion, roster ingestion, player game logs, injury reports, and sportsbook odds.
- Leakage-safe feature engineering using prior-game rolling stats, rest/back-to-back schedules, travel/timezone, and market features.
- Multiple training pipelines: baseline logistic, tree/XGBoost, sequential/LSTM, ensemble, and player projection.
- A FastAPI prediction service and a Streamlit dashboard for interactive review.
- Monitoring and evaluation tooling for backtests, prediction quality, and model promotion.

## Architecture

- `api/` — FastAPI prediction service
- `config/` — canonical NBA team metadata and location configuration
- `data/raw/` — raw ingestion artifacts
- `data/processed/` — cleaned and feature-engineered datasets
- `models/` — saved trained model artifacts and registry metadata
- `scripts/` — ingestion, feature engineering, model training, evaluation, and pipeline orchestration

## Technical Highlights

- Data pipeline design with modular scripts and reusable utilities
- Config-driven metadata for NBA team validation and travel/timezone features
- Leakage prevention through prior-game-only rolling statistics
- Multi-model lifecycle support: training, evaluation, registry, and promotion
- Deployment-ready components using FastAPI, Streamlit, and Docker Compose
- Monitoring/reporting for prediction quality and data/model drift

## Interviewer Keywords for a Software Engineering Intern

- end-to-end pipeline
- ETL / data ingestion
- feature engineering
- leakage-safe modeling
- model training
- API development
- Docker / containerization
- modular architecture
- configuration management
- backtesting
- monitoring / drift detection
- data validation
- automation
- reproducibility
- Python scripting

## Example Discussion Points

- “How does this project keep training features leakage-free?”
    >The pipeline explicitly builds features using only prior-game information. build_features.py creates rolling stats and rest/travel features from historical games, never including future game outcomes.
    For inference, build_inference_features.py generates features only from scheduled games and current player/injury state, so predictions don’t accidentally rely on label data.
    This separation of training and inference feature generation is the key leakage guard.
    
- “What are the key benefits of using a shared config layer for NBA team metadata?”
    >A shared config layer (nba_teams.json, team_locations.json) centralizes team IDs, abbreviations, names, city/state, and timezone data.
    That prevents repeated hardcoding, supports consistent data filtering across ingestion and modeling, and makes updates easier when team metadata changes.
    It also enables travel/timezone-based feature engineering in a reliable way, because all scripts use the same canonical source.

- “How would you add a new data source or a new model type to this pipeline?”
    >For a new data source: add a dedicated ingestion script under scripts that writes to raw, then extend the feature engineering flow to merge the new data into processed features.
    For a new model type: add a new training script (e.g. scripts/train_new_model.py), reuse shared model_utils.py for evaluation and registry saving, and store artifacts under models.
    Because the project is modular, you can plug in the source/model with minimal impact on the existing API and dashboard layers.

- “What deployment and monitoring improvements would you propose next?”
    >Add automated CI/CD for pipeline execution, model training, and Docker image builds.
    Add health checks and metrics for the FastAPI service, plus logging around feature freshness and prediction latency.
    Improve monitoring with drift detection for input features and model outputs, and automate retraining or alerting when data distribution shifts.

- “How does the FastAPI backend work with the Streamlit dashboard in this architecture?”
    >The FastAPI backend exposes prediction endpoints and data access APIs (api), while the Streamlit app consumes those endpoints to render predictions and dashboards.
    This decoupling keeps the service logic separate from the UI logic, so the API can be used by multiple clients and the dashboard stays focused on visualization.
    In practice, you run uvicorn api.main:app for the backend and streamlit run streamlit_app.py for the dashboard, with the dashboard pointing at the backend URL.

## Intern Skills to Highlight

- Python scripting and automation
- Data pipeline and ETL logic
- API/service development
- Docker-based environment setup
- Feature engineering and data cleaning
- Basic model evaluation and reporting
- Writing clear documentation and reproducible workflows
