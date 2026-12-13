"""Cloud Run through gcloud: tagged no-traffic revisions, traffic splits, rollback.

Every operation is a plain `gcloud run ...` command, so what the pipeline does is easy to read in
the logs and easy to repeat by hand.
"""

from __future__ import annotations

import json
import subprocess
from collections.abc import Sequence
from typing import Any

from canarydesk.rollout.platform import Revision, check_weights


class GcloudError(RuntimeError):
    pass


class CloudRunPlatform:
    name = "cloudrun"

    def __init__(
        self,
        service: str,
        region: str,
        project: str,
        secrets: Sequence[str] = (),
        authenticated: bool = False,
        gcloud: str = "gcloud",
        extra_deploy_args: Sequence[str] = (),
    ) -> None:
        self.service, self.region, self.project = service, region, project
        self.secrets = list(secrets)
        self.authenticated = authenticated
        self.gcloud = gcloud
        self.extra_deploy_args = list(extra_deploy_args)
        self._token: str | None = None

    # -- gcloud plumbing -------------------------------------------------------------------
    def _run(self, *args: str) -> str:
        cmd = [self.gcloud, *args, "--region", self.region, "--project", self.project, "--quiet"]
        proc = subprocess.run(cmd, capture_output=True, text=True)
        if proc.returncode != 0:
            raise GcloudError(f"{' '.join(cmd[:4])} failed: {proc.stderr.strip()[-800:]}")
        return proc.stdout

    def describe(self) -> dict[str, Any]:
        out = self._run("run", "services", "describe", self.service, "--format", "json")
        data: dict[str, Any] = json.loads(out)
        return data

    def _traffic_entries(self) -> list[dict[str, Any]]:
        entries: list[dict[str, Any]] = self.describe().get("status", {}).get("traffic", [])
        return entries

    # -- Platform ------------------------------------------------------------------------
    def public_url(self) -> str:
        return str(self.describe()["status"]["url"])

    def auth_headers(self) -> dict[str, str]:
        if not self.authenticated:
            return {}
        if self._token is None:
            proc = subprocess.run(
                [self.gcloud, "auth", "print-identity-token"],
                capture_output=True,
                text=True,
                check=True,
            )
            self._token = proc.stdout.strip()
        return {"Authorization": f"Bearer {self._token}"}

    def traffic(self) -> dict[str, int]:
        weights: dict[str, int] = {}
        for t in self._traffic_entries():
            if t.get("percent"):
                weights[t["revisionName"]] = weights.get(t["revisionName"], 0) + int(t["percent"])
        return weights

    def stable(self) -> Revision | None:
        entries = [t for t in self._traffic_entries() if t.get("percent")]
        if not entries:
            return None
        top = max(entries, key=lambda t: int(t["percent"]))
        name = top["revisionName"]
        url = self._tag_url(name)
        if url is None:
            # Give the serving revision a tag so the canary analysis can read its metrics.
            self._run(
                "run", "services", "update-traffic", self.service, "--update-tags", f"stable={name}"
            )
            url = self._tag_url(name)
        return Revision(name, url or self.public_url())

    def _tag_url(self, revision: str) -> str | None:
        for t in self._traffic_entries():
            if t.get("revisionName") == revision and t.get("tag") and t.get("url"):
                return str(t["url"])
        return None

    def deploy(self, image: str, env: dict[str, str], tag: str) -> Revision:
        args = ["run", "deploy", self.service, "--image", image, "--no-traffic", "--tag", tag]
        if env:
            args += ["--update-env-vars", ",".join(f"{k}={v}" for k, v in sorted(env.items()))]
        if self.secrets:
            args += ["--update-secrets", ",".join(self.secrets)]
        self._run(*args, *self.extra_deploy_args)
        for t in self._traffic_entries():
            if t.get("tag") == tag:
                return Revision(t["revisionName"], t["url"], image, env)
        raise GcloudError(f"deployed, but no revision carries tag '{tag}'")

    def set_traffic(self, weights: dict[str, int]) -> None:
        check_weights(weights)
        spec = ",".join(f"{name}={pct}" for name, pct in weights.items())
        self._run("run", "services", "update-traffic", self.service, "--to-revisions", spec)
