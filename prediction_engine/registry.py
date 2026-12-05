import hashlib
from pathlib import Path

import joblib
from django.conf import settings


class ArtifactError(RuntimeError):
    pass


def _sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def save_model(model, version):
    folder = Path(settings.MODEL_DIR)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{version.algorithm}_{version.side}_{version.id}.joblib"
    joblib.dump(model, path)
    version.artifact_path = str(path)
    version.artifact_sha256 = _sha256(path)
    version.save(update_fields=["artifact_path", "artifact_sha256"])


def load_model(version):
    """Only files this app wrote are loaded, and only if their checksum still matches."""
    path = Path(version.artifact_path) if version.artifact_path else None
    if path is None or not path.exists():
        raise ArtifactError("The model file is missing.")
    if _sha256(path) != version.artifact_sha256:
        raise ArtifactError("The model file does not match its recorded checksum.")
    return joblib.load(path)


def split_holdout(df, fraction=0.2):
    """Chronological split. Development rows whose labels reach into the hold-out are dropped."""
    if not 0 < fraction < 0.5:
        raise ValueError("holdout fraction must be between 0 and 0.5")
    times = df.index.unique().sort_values()
    start = times[int(len(times) * (1 - fraction))]
    holdout = df[df.index >= start]
    development = df[(df.index < start) & (df["label_end"] < start)]
    return development, holdout, start