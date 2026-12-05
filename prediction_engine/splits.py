from dataclasses import dataclass

import numpy as np
import pandas as pd


@dataclass(frozen=True)
class Split:
    fold: int
    train: np.ndarray      # positional row numbers
    test: np.ndarray
    test_start: pd.Timestamp
    test_end: pd.Timestamp
    purged: int            # training rows removed because their labels overlap the test period


def walk_forward_splits(df, n_splits=5, min_train_fraction=0.4):
    """Expanding-window walk-forward splits over time, shared by all pooled instruments.

    Each fold trains on the past and tests on the next block. Training rows whose label window
    (label_end) reaches into the test block are purged, so no label can contain test-period prices.
    """
    if not 0 < min_train_fraction < 1:
        raise ValueError("min_train_fraction must be between 0 and 1")
    times = df.index.unique().sort_values()
    if len(times) < n_splits + 2:
        raise ValueError("Not enough distinct timestamps for this many splits")

    first_test = int(len(times) * min_train_fraction)
    edges = np.linspace(first_test, len(times), n_splits + 1).astype(int)
    if (np.diff(edges) <= 0).any():
        raise ValueError("Too many splits for this much data")

    index = df.index
    label_end = df["label_end"].to_numpy()
    for fold in range(n_splits):
        test_start = times[edges[fold]]
        test_end = times[edges[fold + 1] - 1]
        before = np.asarray(index < test_start)
        train_mask = before & np.asarray(df["label_end"] < test_start)
        test_mask = np.asarray((index >= test_start) & (index <= test_end))
        yield Split(fold, np.flatnonzero(train_mask), np.flatnonzero(test_mask),
                    test_start, test_end, int(before.sum() - train_mask.sum()))