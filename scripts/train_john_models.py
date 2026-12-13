"""
Retrain the 4 ensemble models from John's Colab notebook ("Final_model.ipynb").

Same data steps and settings as the notebook, but run with the package
versions pinned in requirements.txt, so the pickles load on Render.

Usage:
    python scripts/train_john_models.py "New Data - 3-10-2025 (8).csv" [out_dir]

The CSV is John's 800k row Gematrinator export (not committed: 106 MB).
"""
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import joblib
import pandas as pd
import sklearn
import xgboost as xgb
from sklearn import linear_model
from sklearn.ensemble import RandomForestRegressor
from sklearn.linear_model import LinearRegression
from sklearn.metrics import r2_score
from sklearn.model_selection import train_test_split

# Columns, in the order the notebook trains on (Primes is renamed BibleStudy there)
FEATURE_COLUMNS = [
    'Ordinal', 'Reduction', 'Reverse', 'Reverse Reduction', 'Latin',
    'Reverse Sumerian', 'Satanic', 'Reverse Satanic', 'BibleStudy',
    'Trigonal', 'Fibonacci', 'Reverse Primes', 'Reverse Trigonal', 'Chaldean',
]
TARGET = 'Sumerian'
DROP = ['Standard', 'Capitals Mixed', 'Capitals Added', 'Reverse Caps Mixed',
        'Reverse Caps Added', 'Reverse Standard', 'Single Reduction', 'KV Exception',
        'Reverse Single Reduction', 'SKV Exception', 'EHP Exception', 'EP Exception',
        'Keypad']

# Backend file name -> (notebook model, settings)
MODELS = {
    'random_forest.pkl': lambda: RandomForestRegressor(
        n_estimators=100, random_state=42, max_depth=10, n_jobs=-1),
    'xgboost_model.pkl': lambda: xgb.XGBRegressor(
        objective='reg:squarederror', random_state=42, n_estimators=100, max_depth=6),
    'linear_model.pkl': lambda: LinearRegression(),
    'lasso_model.pkl': lambda: linear_model.Lasso(alpha=0.1, max_iter=10000),
}


def main(csv_path: str, out_dir: str = 'ml_models') -> None:
    data = pd.read_csv(csv_path)
    df = data.drop(columns=DROP, errors='ignore').dropna()
    df = df.rename(columns={'Primes': 'BibleStudy'})
    X, y = df[FEATURE_COLUMNS], df[TARGET]
    print(f'Rows: {len(df)} (from {len(data)}), features: {len(FEATURE_COLUMNS)}')

    # Held-out check (the notebook only scored on the training rows)
    X_tr, X_te, y_tr, y_te = train_test_split(X, y, test_size=0.2, random_state=42)

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    report = {}
    for filename, make in MODELS.items():
        holdout = make().fit(X_tr, y_tr)
        test_r2 = r2_score(y_te, holdout.predict(X_te))
        model = make().fit(X, y)  # final model on all rows, as in the notebook
        train_r2 = r2_score(y, model.predict(X))
        joblib.dump(model, out / filename)
        report[filename] = {'train_r2': round(train_r2, 6), 'holdout_r2': round(test_r2, 6)}
        print(f'{filename}: train R2 {train_r2:.6f}, held-out R2 {test_r2:.6f}')

    meta = {
        'trained_at': datetime.now(timezone.utc).isoformat(timespec='seconds'),
        'source_csv': Path(csv_path).name,
        'rows': int(len(df)),
        'features': FEATURE_COLUMNS,
        'target': TARGET,
        'versions': {'scikit-learn': sklearn.__version__, 'xgboost': xgb.__version__,
                     'pandas': pd.__version__},
        'scores': report,
    }
    (out / 'model_info.json').write_text(json.dumps(meta, indent=2))
    print(json.dumps(meta, indent=2))


if __name__ == '__main__':
    main(*sys.argv[1:])
