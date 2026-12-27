"""Select private networking headers for the Wi-Fi kernel API host checks.

UniXNU's installhdrs is authoritative. A fetch-only checkout can pair the
public Kernel.framework with the original XNU BSD networking headers. The
public SDK alone has already stripped the private ctl_rcvd layout with unifdef.
"""
from __future__ import annotations

import argparse
import hashlib
import os
from pathlib import Path
import re
import sys


REPO = Path(__file__).resolve().parents[4]
REVISION = "ac9718fb1af618d5ce8678d0dc6e8a58f252216f"  # apple-oss-distributions/xnu-12377.121.6
SHA256 = "0a10b8fb3bc052df082bdb5a9b758e9d9e74da3cbd05a4d412c003ba5d615b41"
HEADERS = (
    "sys/kern_control.h", "sys/kern_control_private.h", "sys/kpi_mbuf.h", "sys/kernel_types.h",
    "sys/kern_event.h", "sys/kern_event_private.h", "net/kpi_interface.h", "net/if_var_status.h",
    "net/if_var.h", "net/if_var_private.h", "net/if.h", "net/if_private.h", "net/if_ether.h",
    "net/ethernet.h", "net/net_kev.h", "net/bpf.h", "net/bpf_private.h", "net/if_types.h",
    "net/if_media.h",
)


def verified_headers(source):
    payload = {}
    digest = hashlib.sha256()
    for name in sorted(HEADERS):
        data = (source / "bsd" / name).read_bytes().replace(b"\r\n", b"\n")
        payload[name] = data
        digest.update(name.encode("ascii") + b"\0" + hashlib.sha256(data).digest())
    if digest.hexdigest() != SHA256:
        raise ValueError(f"{source}: expected unmodified networking headers from XNU {REVISION}")
    # Keep the exact private posting API. The rest of this raw kernel header
    # declares the socket PCB, whose embedded lock is opaque in the public SDK.
    # Never replace kev_post_msg with the public, vendor-restricted kev_msg_post.
    name = "sys/kern_event_private.h"
    declarations = [line for line in payload[name].splitlines()
                    if re.fullmatch(rb"int\s+kev_post_msg\(struct kev_msg \*event\);", line)]
    if len(declarations) != 1:
        raise ValueError(f"{source}: missing or ambiguous XNU kev_post_msg declaration")
    payload[name] = (b"#pragma once\n#include <sys/kern_event.h>\n__BEGIN_DECLS\n"
                     + declarations[0] + b"\n__END_DECLS\n")
    return payload


def source_candidates():
    if os.environ.get("DAGU_WIFI_XNU_SOURCE"):
        yield Path(os.environ["DAGU_WIFI_XNU_SOURCE"])
        return
    roots = [REPO / "out", REPO.parent / "UniXNU/out"]
    if os.environ.get("UNIXNU_OUT"):
        roots.insert(0, Path(os.environ["UNIXNU_OUT"]))
    for root in roots:
        yield from sorted((root / "feeds").glob("xnu-*"))
        yield root / "dagu/macos-27.3-26C5035r/dagu_macos/tree/refer/xnu"


def select(framework, destination, candidates):
    private = framework / "PrivateHeaders"
    if all((private / name).is_file() for name in (
            "net/kpi_interface.h", "net/if_private.h", "sys/kern_control.h",
            "sys/kern_control_private.h", "sys/kpi_mbuf.h")):
        return private
    for path in candidates:
        try:
            payload = verified_headers(path)
        except (OSError, ValueError) as exc:
            if path.exists():
                print(f"Wi-Fi headers: {exc}", file=sys.stderr)
            continue
        destination.mkdir(parents=True, exist_ok=False)
        for name, data in payload.items():
            target = destination / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        print(f"Wi-Fi headers: verified {len(payload)} original BSD headers from {path} "
              f"(XNU {REVISION})", file=sys.stderr)
        return destination
    raise SystemExit("Wi-Fi needs Kernel.framework PrivateHeaders or the pinned XNU sources. "
                     "Run unixnu fetch --os macos-27 for dagu or set DAGU_WIFI_XNU_SOURCE "
                     f"to XNU {REVISION}. The public SDK alone is insufficient.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("framework", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    print(select(args.framework, args.destination, source_candidates()))
