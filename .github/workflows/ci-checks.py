#!/usr/bin/env python3
"""Which of this repo's check scripts CI runs, and why the rest are not run.

Measured 2026-08-31 in a fresh checkout with no `cluster.yaml`, no `age.key`,
no rendered `kubernetes/` and no cluster: seven of the twelve `check-*` scripts
pass on their own, and five cannot see their subject from here. The five are
listed with the reason rather than dropped, because a list that silently stops
at the runnable ones reads exactly like a list that covers everything.

`--audit` fails if any guard in `scripts/` is in neither list. That is the
failure this file exists for: `#58` added a check script and nothing ran it,
which is how a repo with eleven guards ended up with no CI at all.

The inventory is deliberately not a plain `check-*` glob. It was, for one day,
and the acceptance review found the hole the same evening: a guard whose name
does not start with `check-` was invisible to the audit, **and the output was
byte-identical to full coverage** — `ok 12 check scripts` either way. That is
this file's own failure mode occurring inside this file. It was not
hypothetical: `delivery-check.py` has always been such a file.

So the inventory is "starts with `check-`, or has `check` anywhere in the name",
and the naming convention is no longer load-bearing. A guard called something
else entirely is still invisible; that residue is named here rather than left
to be rediscovered.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

# Exit 0 in a bare checkout. Measured, not assumed.
RUN = [
    # Needs only `cue`, which mise installs for this job — jgct#188. It builds
    # its fixtures in a temp dir and never reads a real cluster.yaml, because
    # `cue vet` echoes the values it rejects.
    "check-api-addr-scope.py",
    # Same needs and same temp-dir fixtures; the `app_repos` boundary
    # (jgct#214 task 3.1).
    "check-app-repos-schema.py",
    # Needs age-keygen; runs the real Plugin.data() from a temp dir with a
    # throwaway key of its own (jgct#214 task 3.2).
    "check-app-repos-plugin.py",
    "check-claude-config-storage-default.py",
    "check-claudecode-postgres-derive.py",
    "check-claudecode-factory-auth.py",
    # Real makejinja renders; exactly one default StorageClass, the block
    # tier, and sc-nas never the default (jgct#257).
    "check-default-storage-class.py",
    "check-claude-instances-default.py",
    "check-encrypt-secrets.sh",
    "check-forwarded-header-trust.py",
    "check-handover-cells.py",
    "check-ks-position-labels.py",
    "check-lb-pool-render.py",
    "check-nas-backup.py",
    "check-private-repo-chain.py",
    "check-node-dns-path.py",
    "check-credential-expiry-pairing.py",
    "check-template-integrity.py",
    # Needs makejinja, cue, age-keygen and yq (all from mise). Renders four
    # fixtures, plus one of them with three tenant scenarios (including the
    # cluster.sample.yaml example), in temp dirs with placeholder credentials
    # and a throwaway key;
    # the `--against <ref>` mode is not run here, see its docstring (jgct#214).
    "check-tenant-render.py",
    # Same tools and fixtures: extras come from jg-extras, the secretRef
    # resolves, clusters without extras are untouched (jgct#217).
    "check-extras-source.py",
    "check-netdev-render.py",
    "check-ha-mcp-render.py",
    "check-chamber-render.py",
    "check-chamber-sign-render.py",
    "check-rakazo-render.py",
    "check-im-session-keep-render.py",
    "check-nfs-provisioner-render.py",
    "check-registry-pull-render.py",
]

#: The one repository TEMPLATE_ONLY runs in. The clone step in
#: template-checks.yaml carries the same name in its `if:`; a unit test holds
#: the two equal.
TEMPLATE_REPO = "ferry133/jg-cluster-template"

# Run here, and nowhere else. A repo made from this template inherits
# `.github/` and runs this workflow on every push (`CLUSTER_REPO_TOPLEVEL` in
# scripts/provision.py; jg-jcc1 and jg-jcc3 have runs). Such a repo has no
# JG_EXTRAS_READ_KEY, so a check that needs it would exit 2 there and turn
# every customer push red — a guard that is always red gets switched off
# (jgct#236 review, fleet-ops-65 [69d6d7]). In any other repo these are
# reported as not run, with the repository named, so a renamed template shows
# up as a skip line rather than as silence.
TEMPLATE_ONLY = {
    # Reads jg-base and jg-extras, which the workflow clones into $RUNNER_TEMP
    # before this step (jgct#235). Without them it exits 2, which fails the
    # run — on purpose, since not seeing jg-extras is the exact gap it exists
    # to close.
    "check-reserved-namespaces.py":
        "compares the template's #ReservedNamespaces with jg-base and jg-extras; "
        "needs JG_EXTRAS_READ_KEY, which only the template repo holds",
    "check-netdev-contract.py":
        "compares check-netdev-render.py's copy of the netdev contract with "
        "jg-base's im/netdev overlay; needs the jg-base clone, which only the "
        "template repo's CI makes",
}

# Cannot see their subject from a bare template checkout. The reason is the
# point: "not run" with a reason is a third outcome, and dropping these from
# the report would make the run look complete.
SKIP = {
    "check-backup-recipient.py":
        "reads the rendered cluster-secrets; exits 2 CANNOT MEASURE here",
    "check-longhorn-backup.py":
        "reads rendered kubernetes/; exits 2 COULD NOT MEASURE here",
    "check-claudecode-auth.py":
        "needs a cluster.yaml, which the template repo does not have",
    "check-lb-pool-covers-live.py":
        "needs a live cluster (kubectl) and the age key to decrypt secrets",
    "check-template-drift.py":
        "compares two repos; needs a per-user repo to compare against",
    # Not named `check-*`, and invisible to the audit until 2026-09-01. Its
    # subcommands each need something this checkout has not got — a domain, a
    # kubeconfig, an escrowed key — so SKIP is where it belongs. The defect was
    # never that it did not run; it was that nothing could tell it had not been
    # classified.
    "delivery-check.py":
        "subcommands need a domain, a kubeconfig or an escrowed key; run at delivery",
}


def scripts_present() -> set[str]:
    """Every file in `scripts/` that looks like a guard.

    Two globs, not one. `check-*` alone was the whole inventory until the
    `#59` acceptance review, and it silently excluded `delivery-check.py` while
    printing the same line it prints when nothing is missing.
    """
    d = ROOT / "scripts"
    prefixed = {p.name for p in d.glob("check-*") if p.is_file()}
    infixed = {
        p.name
        for p in d.glob("*")
        if p.is_file() and "check" in p.name and not p.name.startswith("check-")
    }
    return prefixed | infixed


def audit() -> int:
    present, known = scripts_present(), set(RUN) | set(SKIP) | set(TEMPLATE_ONLY)
    unclassified = sorted(present - known)
    missing = sorted(known - present)
    for name in unclassified:
        print(f"FAIL  scripts/{name} is in neither RUN nor SKIP")
        print("      A guard with no runner is how #59 happened. Add it to RUN,")
        print("      or to SKIP with the reason it cannot run here.")
        print("      (Counted because the name starts with `check-` or contains")
        print("      `check`. A guard named neither is still invisible — say so")
        print("      in the name, or add it to a list here by hand.)")
    for name in missing:
        print(f"FAIL  {name} is listed here but not in scripts/")
        print("      A list naming a file that no longer exists still reads as")
        print("      coverage.")
    if unclassified or missing:
        return 1
    print(f"ok    {len(present)} guards found in scripts/, {len(RUN)} run here, "
          f"{len(TEMPLATE_ONLY)} only in {TEMPLATE_REPO}, "
          f"{len(SKIP)} cannot see their subject from a bare checkout")
    return 0


def plan(repository: str | None) -> tuple[list[str], dict[str, str]]:
    """What runs and what is reported as not run, in `repository`.

    `repository` is `$GITHUB_REPOSITORY`. Unset means a local run, which is a
    maintainer in a template checkout, so the template-only checks run.
    """
    if repository is None or repository == TEMPLATE_REPO:
        return RUN + list(TEMPLATE_ONLY), dict(SKIP)
    skip = dict(SKIP)
    for name, reason in TEMPLATE_ONLY.items():
        skip[name] = f"only runs in {TEMPLATE_REPO}, this is {repository}: {reason}"
    return list(RUN), skip


def run() -> int:
    failed = []
    to_run, to_skip = plan(os.environ.get("GITHUB_REPOSITORY") or None)
    for name in to_run:
        path = ROOT / "scripts" / name
        cmd = (["bash", str(path)] if path.suffix == ".sh"
               else ["python3", str(path)])
        print(f"\n──────── {name}", flush=True)
        rc = subprocess.run(cmd, cwd=ROOT).returncode
        print(f"exit={rc}", flush=True)
        if rc != 0:
            failed.append((name, rc))

    print("\n" + "=" * 60)
    for name, reason in sorted(to_skip.items()):
        print(f"not run  {name} — {reason}")
    print("=" * 60)

    if failed:
        for name, rc in failed:
            print(f"::error::{name} exited {rc}")
        return 1
    print(f"ok — {len(to_run)} check scripts passed, {len(to_skip)} not run (above)")
    return 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--audit", action="store_true")
    ap.add_argument("--run", action="store_true")
    args = ap.parse_args()
    if not (args.audit or args.run):
        ap.error("pass --audit or --run")
    # data()-based checks derive secrets from age.key (jgct#85: postgres
    # password; cookie secret). A CI checkout has none, so mint a throwaway for
    # the run and remove it after. One place, so a NEW data() check needs no
    # age.key wiring of its own -- the fragile alternative is stubbing age_key
    # in every such check and remembering to in the next one.
    if args.run:
        _age = ROOT / "age.key"
        if not _age.exists():
            subprocess.run(["age-keygen", "-o", str(_age)],
                           check=True, capture_output=True)
            import atexit
            atexit.register(lambda: _age.unlink(missing_ok=True))
    sys.exit((audit() if args.audit else 0) or (run() if args.run else 0))
