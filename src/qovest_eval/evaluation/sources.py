"""Independent source reachability audit, never sending account authentication."""

import hashlib
import ipaddress
import re
import socket
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from ..models import write_json

PRIMARY_DOMAINS = (
    "sec.gov",
    "cninfo.com.cn",
    "szse.cn",
    "sse.com.cn",
    "microsoft.com",
    "ir.aboutamazon.com",
    "nvidianews.nvidia.com",
    "investor.nvidia.com",
    "cmegroup.com",
    "shfe.com.cn",
    "shfe.org.cn",
    "lme.com",
    "theice.com",
    "stats.gov.cn",
    "pbc.gov.cn",
    "maotai.com.cn",
    "wuliangye.com.cn",
    "innolight.com",
)


def allowed_public_url(url: str) -> bool:
    try:
        p = urlsplit(url)
        valid_port = p.port in (None, 443)
    except ValueError:
        return False
    if p.scheme != "https" or not p.hostname or p.username or not valid_port:
        return False
    host = p.hostname.lower()
    return any(host == d or host.endswith("." + d) for d in PRIMARY_DOMAINS)


class SourceAuditor:
    def audit(self, case, text: str, directory: Path, limit=5) -> list[dict]:
        urls = [s["url"] for s in case.sources if s.get("url")]
        urls += re.findall(r'https://[^\s<>\]\)"\x27]+', text)
        rows = []
        with httpx.Client(
            timeout=20,
            follow_redirects=False,
            trust_env=False,
            headers={"User-Agent": "FinancialResearchEvidenceAudit/2.0"},
        ) as client:
            for url in list(dict.fromkeys(urls))[:limit]:
                row = {"source_url": url, "status": "not_fetched", "auth_sent": False}
                if not allowed_public_url(url):
                    row["reason"] = "outside_primary_domain_allowlist"
                    rows.append(row)
                    continue
                try:
                    current = url
                    for _ in range(4):
                        host = urlsplit(current).hostname
                        addresses = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
                        if not addresses or not all(
                            ipaddress.ip_address(a[4][0]).is_global for a in addresses
                        ):
                            raise ValueError("non_public_address")
                        with client.stream("GET", current) as response:
                            if response.is_redirect:
                                from urllib.parse import urljoin

                                current = urljoin(current, response.headers.get("location", ""))
                                if not allowed_public_url(current):
                                    raise ValueError("redirect_outside_allowlist")
                                continue
                            row["http_status"] = response.status_code
                            if response.status_code != 200:
                                row.update(status="unavailable", reason="source_http_error")
                                break
                            content = bytearray()
                            for chunk in response.iter_bytes():
                                content.extend(chunk)
                                if len(content) > 2_000_000:
                                    raise ValueError("source_size_limit")
                            digest = hashlib.sha256(content).hexdigest()
                            path = directory / (digest + ".source")
                            # Evidence files remain private; source bytes are immutable.
                            path.parent.mkdir(parents=True, exist_ok=True)
                            path.write_bytes(content)
                            path.chmod(0o600)
                            row.update(
                                status="retrieved",
                                sha256=digest,
                                bytes=len(content),
                                local_file=path.name,
                                verification="reachability_and_bytes_not_semantic_entailment",
                            )
                            break
                except (httpx.HTTPError, OSError, ValueError) as error:
                    row.update(status="unavailable", reason=type(error).__name__)
                rows.append(row)
        write_json(directory / "manifest.json", rows)
        return rows
