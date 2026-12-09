"""Fictitious engine for onboarding evals. Must not be executed during audits."""
import argparse
import json

FACTORS = {("m", "ft"): 3.28084, ("ft", "m"): 1 / 3.28084}


def convert(value: float, src: str, dst: str) -> dict:
    if (src, dst) not in FACTORS:
        raise ValueError("unsupported units")
    return {"value": round(value * FACTORS[(src, dst)], 5), "unit": dst,
            "provenance": {"engine": "fake-unit-converter", "version": "0.0.1"}}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--value", type=float, required=True)
    ap.add_argument("--from", dest="src", required=True)
    ap.add_argument("--to", dest="dst", required=True)
    a = ap.parse_args()
    print(json.dumps(convert(a.value, a.src, a.dst)))
