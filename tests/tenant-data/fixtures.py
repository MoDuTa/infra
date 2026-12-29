"""Only business identifiers are stable across fresh databases."""

MARKERS = {"001": ("서울시험라일락", "1100098701"), "002": ("대전시험솔나무", "3000098702")}
CHANGED = "서울변경해바라기"
BACKEND = "5a5ebedf2b979fc3c79334b30a59417d4d59eee2"
WEB = "085bc77aad0869738c1ef89d6a1e7b4024a007bb"
AUTH = "9efc859cbbd38c5253c796632bdb7a972b3e62c1"
AUTH_TREE = "d6fd4b5899a440ba1a9eb983da1c3a70f96904c7"


def require(ok, message):
    if not ok:
        raise ValueError(message)


def expected(mode, changed=False):
    if mode == "station":
        return [["001", "시청 시험소", 1 if changed else 4], ["002", "둔산 시험소", 2]]
    require(mode == "admin", "unknown suite")
    return [[key, CHANGED if changed and key == "001" else name, code, "TENANT_GENERAL", "ACTIVE"]
            for key, (name, code) in MARKERS.items()]


def check_rows(rows, mode, changed=False):
    target = expected(mode, changed)
    require(rows == target and all(type(a) is type(b) for row, want in zip(rows, target)
                                   for a, b in zip(row, want)), "fixture mismatch")
