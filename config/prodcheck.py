def production_problems(secret_key, allowed_hosts, encryption_keys):
    problems = []
    if not secret_key or len(secret_key) < 50 or secret_key.startswith("django-insecure"):
        problems.append("SECRET_KEY must be a random string of at least 50 characters.")
    if not allowed_hosts or "*" in allowed_hosts:
        problems.append("ALLOWED_HOSTS must list your real host names (no wildcard).")
    if not encryption_keys:
        problems.append("FIELD_ENCRYPTION_KEY is not set.")
    return problems