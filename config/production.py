import re


def strong_secret(key):
    marker = re.sub(r"[^a-z0-9]", "", key.lower())
    placeholders = ("djangoinsecure", "changeme", "changethis", "replacewith", "placeholder")
    prefixes = ("development", "devkey", "devsecret", "testkey", "testsecret", "yoursecret")
    return (len(key) >= 50 and len(set(key)) >= 16 and not any(word in marker for word in placeholders)
            and not marker.startswith(prefixes))
