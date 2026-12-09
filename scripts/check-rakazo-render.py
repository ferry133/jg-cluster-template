#!/usr/bin/env python3
"""rakazo/rakazo and hindsight/hindsight render their cluster-secrets keys; nothing else moves.

jg-extras#34. On real makejinja renders of the fixtures check-tenant-render.py
maintains:

1. **Absent, no change**: no fixture renders a RAKAZO_* or HINDSIGHT_* key.
   With `--against <ref>` each is byte-identical to the template at <ref>.
2. **rakazo**: cluster-secrets gains exactly the eight RAKAZO_* keys (nine
   with rakazo_sandbox_cpu_limit). The six secrets are each
   HMAC-SHA256(age private key, "rakazo-<name>:<cluster_name>") in hex --
   recomputed HERE, independently of plugin.py, so a wrong label or input
   there fails -- and all six differ. RAKAZO_HINDSIGHT is `off`. Only ks.yaml
   and cluster-secrets differ from the same cluster without the extra, and no
   other cluster-secrets key changes. A pin replaces exactly its derived value.
3. **both**: RAKAZO_HINDSIGHT is `on`; HINDSIGHT_ANTHROPIC_API_KEY carries the
   fixture's key; HINDSIGHT_POSTGRES_PASSWORD is derived the same way.
4. **Refusals**, each for its own reason and with no value in the message: a
   rakazo_* field without the rakazo extra; a hindsight_* field without the
   hindsight extra; a pin that is not 64 lowercase hex. cue vet refuses rakazo
   without rakazo_owner_email and hindsight without its key, and accepts the
   good scenarios.

Exit 0 pass, 1 fail, 2 could not measure. A failure wins.
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import importlib.util
import re
import subprocess
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent


def _load(name: str, file: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / file)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


tr = _load("tr", "check-tenant-render.py")

KS, CS = tr.KS, tr.CS
BASE = "appliance-instances-auth0"   # already lists an extra, so GitRepository jg-extras exists either way
RAKAZO, HINDSIGHT = "rakazo/rakazo", "hindsight/hindsight"
EMAIL = "owner@example.invalid"
HS_KEY = "placeholder-hindsight-anthropic-key"
DERIVED = ("postgres_password", "app_db_password", "encryption_key",
           "better_auth_secret", "screen_proxy_secret", "owner_password")
RAKAZO_KEYS = {f"RAKAZO_{n.upper()}" for n in DERIVED} | {"RAKAZO_OWNER_EMAIL", "RAKAZO_HINDSIGHT"}
HINDSIGHT_KEYS = {"HINDSIGHT_ANTHROPIC_API_KEY", "HINDSIGHT_POSTGRES_PASSWORD"}
PIN = "ab" * 32


def fixture(name: str) -> dict:
    f = next((f for n, f, _ in tr.FIXTURES if n == name), None)
    if f is None:
        raise tr.CannotMeasure(f"fixture {name!r} is gone from check-tenant-render.py")
    return dict(f)


def with_extras(f: dict, *extras: str, **fields) -> dict:
    return dict(f, extras=list(f.get("extras") or []) + list(extras), **fields)


def secrets(files: dict[str, bytes]) -> dict:
    for d in tr.docs(files.get(CS, b"")):
        if tr.ident(d) == ("Secret", "cluster-secrets"):
            return d.get("stringData") or {}
    raise tr.CannotMeasure(f"no Secret cluster-secrets in {CS}")


def expected(key_file: Path, label: str, cluster: str) -> str:
    m = re.search(r"(AGE-SECRET-KEY-[\w]+)", key_file.read_text())
    if not m:
        raise tr.CannotMeasure("generated age.key has no private key line")
    return hmac.new(m.group(1).encode(), f"{label}:{cluster}".encode(), hashlib.sha256).hexdigest()


def check_on(label: str, quiet: dict[str, bytes], files: dict[str, bytes], key: Path,
             cluster: str, hindsight: bool, pins: dict | None = None) -> list[str]:
    bad, pins = [], pins or {}
    q, s = secrets(quiet), secrets(files)
    want_keys = RAKAZO_KEYS | (HINDSIGHT_KEYS if hindsight else set())
    added = set(s) - set(q)
    if added != want_keys:
        bad.append(f"[{label}] cluster-secrets gained {sorted(added)}, expected {sorted(want_keys)}")
    changed = sorted(k for k in set(q) & set(s) if q[k] != s[k])
    if changed or set(q) - set(s):
        bad.append(f"[{label}] other cluster-secrets keys moved: changed {changed}, lost {sorted(set(q) - set(s))}")
    values = []
    for n in DERIVED:
        k = f"RAKAZO_{n.upper()}"
        want = pins.get(f"rakazo_{n}") or expected(key, f"rakazo-{n.replace('_', '-')}", cluster)
        values.append(s.get(k))
        if s.get(k) != want:
            bad.append(f"[{label}] {k} is not {'the pinned value' if f'rakazo_{n}' in pins else 'HMAC(age.key, its label)'}")
    if len(set(values)) != len(values):
        bad.append(f"[{label}] two RAKAZO_ secrets are equal")
    if s.get("RAKAZO_OWNER_EMAIL") != EMAIL:
        bad.append(f"[{label}] RAKAZO_OWNER_EMAIL does not carry the fixture's email")
    if s.get("RAKAZO_HINDSIGHT") != ("on" if hindsight else "off"):
        bad.append(f"[{label}] RAKAZO_HINDSIGHT is {s.get('RAKAZO_HINDSIGHT')!r}, expected {'on' if hindsight else 'off'!r}")
    if hindsight:
        if s.get("HINDSIGHT_ANTHROPIC_API_KEY") != HS_KEY:
            bad.append(f"[{label}] HINDSIGHT_ANTHROPIC_API_KEY does not carry the fixture's key")
        if s.get("HINDSIGHT_POSTGRES_PASSWORD") != expected(key, "hindsight-postgres-password", cluster):
            bad.append(f"[{label}] HINDSIGHT_POSTGRES_PASSWORD is not HMAC(age.key, its label)")
    stray = [d for d in tr.diff_names(quiet, files) if d not in (f"differs: {KS}", f"differs: {CS}")]
    if stray:
        bad.append(f"[{label}] more than ks.yaml and cluster-secrets moved: {stray}")
    return bad


REFUSALS = [
    # (name, fixture builder, reason substring)
    ("rakazo-field-without-extra",
     lambda: dict(fixture(BASE), rakazo_owner_email=EMAIL), "rakazo_owner_email but extras does not list"),
    ("hindsight-field-without-extra",
     lambda: with_extras(fixture(BASE), RAKAZO, rakazo_owner_email=EMAIL, hindsight_anthropic_api_key=HS_KEY),
     "hindsight_anthropic_api_key but extras does not list"),
    ("pin-not-hex64",
     lambda: with_extras(fixture(BASE), RAKAZO, rakazo_owner_email=EMAIL, rakazo_encryption_key="not-hex-and-short"),
     "rakazo_encryption_key is set but is not 64 lowercase hex"),
]
SECRET_LIKE = ("not-hex-and-short", HS_KEY)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--tree", type=Path, default=ROOT)
    ap.add_argument("--against", metavar="REF")
    args = ap.parse_args()
    failures: list[str] = []
    passed = refusals = 0
    try:
        base = fixture(BASE)
        cluster = base["cluster_name"]
        with tempfile.TemporaryDirectory(prefix="rakazo-render.") as tmp:
            key = Path(tmp) / "age.key"
            subprocess.run([tr.tool("age-keygen"), "-o", str(key)], capture_output=True, check=True)
            ref_tree = None
            if args.against:
                ref_tree = Path(tmp) / "ref"
                ref_tree.mkdir()
                tr.checkout(args.against, ref_tree)

            def render(f):
                return tr.render(args.tree, f, [], key)

            # 1. absent
            for name, fx, nodes in tr.FIXTURES:
                try:
                    files = tr.render(args.tree, fx, nodes, key)
                    before = tr.render(ref_tree, fx, nodes, key) if ref_tree else None
                except RuntimeError as e:
                    failures.append(f"[{name}] render failed: {e}")
                    continue
                bad = [f"[{name}] no extra, yet cluster-secrets has {k}"
                       for k in secrets(files) if k.startswith(("RAKAZO_", "HINDSIGHT_"))]
                if before is not None:
                    bad += [f"[{name}] differs from {args.against}: {d}" for d in tr.diff_names(before, files)]
                failures += bad
                if not bad:
                    passed += 1
                    print(f"ok  [{name}] no RAKAZO_/HINDSIGHT_ key"
                          + (f"; byte-identical to {args.against}" if before is not None else ""))

            # 2-3. on
            quiet = render(base)
            for label, fx, hs, pins in (
                ("rakazo", with_extras(base, RAKAZO, rakazo_owner_email=EMAIL), False, None),
                ("rakazo+hindsight", with_extras(base, RAKAZO, HINDSIGHT, rakazo_owner_email=EMAIL,
                                                 hindsight_anthropic_api_key=HS_KEY), True, None),
                ("rakazo-pinned", with_extras(base, RAKAZO, rakazo_owner_email=EMAIL,
                                              rakazo_encryption_key=PIN), False, {"rakazo_encryption_key": PIN}),
            ):
                bad = check_on(label, quiet, render(fx), key, cluster, hs, pins)
                failures += bad
                if not bad:
                    passed += 1
                    print(f"ok  [{label}] exactly the expected keys, each derived (or pinned) as stated; nothing else moved")
            # the optional CPU limit
            s = secrets(render(with_extras(base, RAKAZO, rakazo_owner_email=EMAIL, rakazo_sandbox_cpu_limit="500m")))
            if s.get("RAKAZO_SANDBOX_CPU_LIMIT") != "500m":
                failures.append(f"[cpu-limit] RAKAZO_SANDBOX_CPU_LIMIT is {s.get('RAKAZO_SANDBOX_CPU_LIMIT')!r}, expected '500m'")
            else:
                passed += 1
                print("ok  [cpu-limit] RAKAZO_SANDBOX_CPU_LIMIT carries rakazo_sandbox_cpu_limit")

            # 4. refusals
            for name, build, reason in REFUSALS:
                try:
                    render(build())
                except RuntimeError as e:
                    msg = str(e)
                    if reason not in msg:
                        failures.append(f"[{name}] refused, but not for its own reason (no {reason!r}): {msg[-200:]}")
                    elif any(v in msg for v in SECRET_LIKE):
                        failures.append(f"[{name}] refused, and the message carries the value")
                    else:
                        refusals += 1
                        print(f"ok  [{name}] refused: {reason!r}")
                    continue
                failures.append(f"[{name}] rendered; it must be refused ({reason!r})")
            vets = (
                ("vet-rakazo", with_extras(base, RAKAZO, rakazo_owner_email=EMAIL), True),
                ("vet-both", with_extras(base, RAKAZO, HINDSIGHT, rakazo_owner_email=EMAIL,
                                         hindsight_anthropic_api_key=HS_KEY), True),
                ("vet-rakazo-no-email", with_extras(base, RAKAZO), False),
                ("vet-hindsight-no-key", with_extras(base, HINDSIGHT), False),
                ("vet-cpu-limit-bad", with_extras(base, RAKAZO, rakazo_owner_email=EMAIL,
                                                  rakazo_sandbox_cpu_limit="two"), False),
                # jgct#282: a bare number passes YAML as a string here but lands
                # as an int in the ConfigMap after Flux substitution.
                ("vet-cpu-limit-bare-number", with_extras(base, RAKAZO, rakazo_owner_email=EMAIL,
                                                          rakazo_sandbox_cpu_limit="2"), False),
                ("vet-cpu-limit-decimal", with_extras(base, RAKAZO, rakazo_owner_email=EMAIL,
                                                      rakazo_sandbox_cpu_limit="1.5"), False),
                ("vet-cpu-limit-millicores", with_extras(base, RAKAZO, rakazo_owner_email=EMAIL,
                                                         rakazo_sandbox_cpu_limit="2000m"), True),
            )
            for name, fx, accept in vets:
                problem = tr.vet(args.tree, fx, [])
                if (problem is None) != accept:
                    failures.append(f"[{name}] cue vet {'refused' if problem else 'accepted'} it"
                                    + (f": {problem}" if problem and not any(v in problem for v in SECRET_LIKE) else ""))
                else:
                    print(f"ok  [{name}] cue vet {'accepts' if accept else 'refuses'}")
    except tr.CannotMeasure as e:
        if failures:
            print("\n".join("FAIL " + f for f in failures))
            return 1
        print(f"COULD NOT MEASURE: {e}")
        return 2
    except RuntimeError as e:
        failures.append(f"a good scenario failed to render (guard or template defect): {e}")
    if failures:
        print("\n".join("FAIL " + f for f in failures))
        return 1
    print(f"PASS -- {passed} render cases"
          + (f" (absent cases byte-identical to {args.against})" if args.against else "")
          + f"; {refusals}/{len(REFUSALS)} refusals each for its own reason; {len(vets)} cue vet verdicts")
    return 0


if __name__ == "__main__":
    sys.exit(main())
