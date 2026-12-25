"""Step 9 Lookbook poster (900x1200) contract & Vertex AI Virtual Try-On interface validator."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from .catalog_validator import sanitize_pwa_dir_label
from .collect_style_knowledge import utc_now_iso


def validate_render_spec(
    policy: dict[str, Any],
    pwa_dir: Path | None = None,
) -> dict[str, Any]:
    """Validate 900x1200 poster contract, thumbnail checksums, and Vertex Try-On adapter schema."""
    spec = policy.get("render_spec") or {}
    issues: list[str] = []

    width = int(spec.get("poster_width", 0) or 0)
    height = int(spec.get("poster_height", 0) or 0)
    fmt = str(spec.get("format") or "")
    target_step = int(spec.get("target_step", 0) or 0)
    thumbs = list(spec.get("required_thumbnail_assets") or [])
    vertex = spec.get("vertex_tryon_interface") or {}

    if (width, height) != (900, 1200):
        issues.append(f"poster dimensions must be 900x1200, got {width}x{height}")
    if fmt != "image/png":
        issues.append(f"poster format must be image/png, got {fmt!r}")
    if target_step != 9:
        issues.append(f"render_spec target_step must be 9, got {target_step}")
    if len(thumbs) < 4:
        issues.append(f"expected at least 4 required_thumbnail_assets, got {len(thumbs)}")

    required_inputs = list(vertex.get("required_inputs") or [])
    if not vertex.get("provider"):
        issues.append("vertex_tryon_interface missing provider")
    if vertex.get("enabled") is True and vertex.get("mode") == "contract_only":
        issues.append("vertex_tryon_interface cannot be enabled while mode=='contract_only'")
    for req_key in ("person_image_uri", "garment_image_uri", "shade_profile"):
        if req_key not in required_inputs:
            issues.append(f"vertex_tryon_interface missing required input '{req_key}'")

    safe_pwa_label = sanitize_pwa_dir_label(pwa_dir)
    disk_checked = bool(pwa_dir is not None and pwa_dir.exists())
    thumb_records: list[dict[str, Any]] = []
    missing_thumbs: list[str] = []

    if disk_checked and pwa_dir is not None:
        for rel in thumbs:
            fp = pwa_dir / rel
            if not fp.is_file():
                missing_thumbs.append(rel)
                issues.append(f"missing render thumbnail asset: {rel}")
                continue
            data = fp.read_bytes()
            if len(data) < 200:
                issues.append(f"render thumbnail unexpectedly tiny ({len(data)} bytes): {rel}")
            thumb_records.append(
                {
                    "path": rel,
                    "bytes": len(data),
                    "sha256": hashlib.sha256(data).hexdigest()[:16],
                }
            )

    return {
        "schema_version": 1,
        "generated_at": utc_now_iso(),
        "passed": len(issues) == 0,
        "poster": {"width": width, "height": height, "format": fmt, "target_step": target_step},
        "thumbnails": {
            "disk_checked": disk_checked,
            "pwa_dir": safe_pwa_label,
            "expected_count": len(thumbs),
            "present_count": len(thumb_records) if disk_checked else len(thumbs),
            "missing": missing_thumbs,
            "records": thumb_records,
        },
        "vertex_tryon_interface": {
            "provider": vertex.get("provider"),
            "enabled": bool(vertex.get("enabled", False)),
            "mode": vertex.get("mode", "contract_only"),
            "required_inputs": required_inputs,
            "output_mime": vertex.get("output_mime", "image/png"),
        },
        "issues": issues,
    }
