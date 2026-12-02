#!/usr/bin/env python3
# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Scaffold, validate, stage, and sync use-case folders under configs/usecase/."""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
import uuid
import zipfile
from pathlib import Path

try:
    import yaml
except ModuleNotFoundError:
    sys.exit("ERROR: PyYAML is required. Install it with:  python3 -m pip install pyyaml")

APP_DIR = Path(__file__).resolve().parent.parent
USECASES_DIR = APP_DIR / "configs" / "usecase"
WEBSERVER_DIR = APP_DIR.parent / "scenescape" / "webserver"
REQUIRED = ("scene-config.yaml", "rules.yaml", "patterns.yaml", "alert-config.yaml")
NAME_RE = re.compile(r"[a-z0-9][a-z0-9-]*")


def usecase_dir(name: str) -> Path:
    path = USECASES_DIR / name
    if not path.is_dir():
        available = sorted(p.name for p in USECASES_DIR.iterdir() if p.is_dir())
        sys.exit(f"ERROR: use case '{name}' not found in {USECASES_DIR}. Available: {available}")
    return path


def load_scene(directory: Path) -> dict:
    data = yaml.safe_load((directory / "scene-config.yaml").read_text()) or {}
    scenes = data.get("scenes") or []
    if not scenes or not scenes[0].get("scene_name"):
        sys.exit(f"ERROR: scenes[0].scene_name is required in {directory / 'scene-config.yaml'}")
    return scenes[0]


def scene_zip_name(scene: dict) -> str:
    return scene.get("scene_zip") or f"{scene['scene_name'].replace(' ', '-')}.zip"


def find_scene_zip(directory: Path, scene: dict) -> Path | None:
    for parent in (directory, WEBSERVER_DIR):
        path = parent / scene_zip_name(scene)
        if path.is_file():
            return path
    return None


def read_scene_json(zip_path: Path) -> dict:
    with zipfile.ZipFile(zip_path) as archive:
        names = [n for n in archive.namelist() if n.endswith(".json")]
        if not names:
            sys.exit(f"ERROR: no scene JSON inside {zip_path}")
        return json.loads(archive.read(names[0]))


def find_base_zip(name: str) -> Path | None:
    candidates = [WEBSERVER_DIR / name, *sorted(USECASES_DIR.glob(f"*/{name}"))]
    return next((p for p in candidates if p.is_file()), None)


def points_lines(regions: dict[str, list]) -> list[str]:
    return [
        f"{name}: {json.dumps([[round(v, 3) for v in point] for point in points])}"
        for name, points in regions.items()
    ]


def replace_block(text: str, key: str, children: list[str] | None) -> str | None:
    """Replace the lines nested under the first `key:`; children=None drops the key too."""
    lines = text.splitlines()
    for start, line in enumerate(lines):
        match = re.fullmatch(rf"(\s*){re.escape(key)}:\s*", line)
        if not match:
            continue
        indent = len(match.group(1))
        end = start + 1
        while end < len(lines) and (
            not lines[end].strip() or len(lines[end]) - len(lines[end].lstrip()) > indent
        ):
            end += 1
        while end > start + 1 and not lines[end - 1].strip():
            end -= 1
        block = [] if children is None else [line] + [" " * (indent + 2) + c for c in children]
        return "\n".join(lines[:start] + block + lines[end:]) + "\n"
    return None


def cmd_new(args: argparse.Namespace) -> None:
    if not NAME_RE.fullmatch(args.name):
        sys.exit("ERROR: NAME must be lowercase letters, digits, and hyphens (e.g. bakery-hygiene)")
    source = usecase_dir(args.source)
    target = USECASES_DIR / args.name
    if target.exists():
        sys.exit(f"ERROR: {target} already exists")
    video = Path(args.video).expanduser() if args.video else None
    if video and not video.is_file():
        sys.exit(f"ERROR: video not found: {video}")

    target.mkdir()
    for filename in REQUIRED:
        text = (source / filename).read_text()
        text = re.sub(r"^# Scenario: .*$", f"# Scenario: {args.name}", text, count=1, flags=re.M)
        (target / filename).write_text(text)

    scene_config = target / "scene-config.yaml"
    text = scene_config.read_text()
    text = re.sub(r"^(\s*-?\s*scene_name:).*$", rf"\1 {args.name}", text, count=1, flags=re.M)
    text = re.sub(r"^(\s*scene_zip:).*$", rf"\1 {args.name}.zip", text, count=1, flags=re.M)
    if video:
        camera = str(load_scene(source)["cameras"][0])
        shutil.copy(video, target / f"{camera}.mp4")
        text = replace_block(text, "sample_video_urls", None) or text
    # Same video as the template: reuse its map and calibration, only zones differ.
    source_scene = load_scene(source)
    base_zip = None if video else find_scene_zip(source, source_scene)
    if base_zip:
        zones = source_scene.get("zones") or {}
        regions = {
            r["name"]: r["points"]
            for r in read_scene_json(base_zip).get("regions", [])
            if r.get("name") in zones
        }
        text = re.sub(
            r"^(\s*)(scene_zip:.*)$",
            lambda m: "\n".join(
                [
                    m.group(0),
                    f"{m.group(1)}base_scene_zip: {base_zip.name}",
                    f"{m.group(1)}# Zone corners in map metres; the scene zip is generated from base_scene_zip.",
                    f"{m.group(1)}zone_points:",
                    *[f"{m.group(1)}  {line}" for line in points_lines(regions)],
                ]
            ),
            text,
            count=1,
            flags=re.M,
        )
    scene_config.write_text(text)

    print(f"Created {target} from '{args.source}'. Next steps:")
    if base_zip:
        print(f"  1. Edit zones / zone_points in {scene_config.relative_to(APP_DIR)}")
        print("  2. Edit rules.yaml / patterns.yaml / alert-config.yaml for the new behaviour")
        print(f"  3. make up USE_CASE={args.name}   (the scene zip is generated from {base_zip.name})")
        return
    print(f"  1. make up USE_CASE={args.name}            (starts without a scene the first time)")
    print("  2. In the SceneScape UI create the scene, camera and zones, using the names in")
    print(f"     {scene_config.relative_to(APP_DIR)}")
    print(f"  3. make export-scene USE_CASE={args.name}  (saves the scene zip and syncs zone/camera names)")
    print("  4. Edit rules.yaml / patterns.yaml / alert-config.yaml for the new behaviour")
    print(f"  5. make down && make up USE_CASE={args.name}")


def cmd_build_scene(args: argparse.Namespace) -> None:
    directory = usecase_dir(args.name)
    scene = load_scene(directory)
    base_name = scene.get("base_scene_zip")
    if not base_name:
        return
    base_zip = find_base_zip(base_name)
    if base_zip is None:
        sys.exit(f"ERROR: base_scene_zip '{base_name}' not found in {WEBSERVER_DIR} or {USECASES_DIR}/*/")

    with zipfile.ZipFile(base_zip) as archive:
        files = {n: archive.read(n) for n in archive.namelist() if not n.endswith("/")}
    json_name = next((n for n in files if n.endswith(".json")), None)
    if json_name is None:
        sys.exit(f"ERROR: no scene JSON inside {base_zip}")
    data = json.loads(files.pop(json_name))

    scene_name = scene["scene_name"]
    scene_uid = str(uuid.uuid5(uuid.NAMESPACE_DNS, scene_name))
    data["uid"], data["name"] = scene_uid, scene_name
    for camera in data.get("cameras", []):
        camera["scene"] = scene_uid

    base_regions = {r.get("name"): r for r in data.get("regions", [])}
    template = next(iter(base_regions.values()), {"buffer_size": 0, "height": 1, "volumetric": False})
    zone_points = scene.get("zone_points") or {}
    regions = []
    for zone in scene.get("zones") or {}:
        points = zone_points.get(zone) or base_regions.get(zone, {}).get("points")
        valid = isinstance(points, list) and len(points) >= 3 and all(
            isinstance(p, list) and len(p) == 2 and all(isinstance(v, (int, float)) for v in p)
            for p in points
        )
        if not valid:
            sys.exit(f"ERROR: zone '{zone}' needs zone_points with at least 3 [x, y] corners")
        regions.append(
            {
                **base_regions.get(zone, template),
                "uid": str(uuid.uuid5(uuid.NAMESPACE_DNS, f"{scene_name}/{zone}")),
                "name": zone,
                "points": points,
                "scene": scene_uid,
            }
        )
    data["regions"] = regions

    # SceneScape import needs one JSON per zip and resource names containing the scene name.
    target = directory / scene_zip_name(scene)
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(f"{target.stem}/{scene_name}.json", json.dumps(data, indent=2))
        for name, content in files.items():
            archive.writestr(f"{target.stem}/{scene_name}{Path(name).suffix}", content)
    print(f"  ✓ generated {target.name} from {base_zip.name} with zones {[r['name'] for r in regions]}")


def cmd_check(args: argparse.Namespace) -> None:
    directory = usecase_dir(args.name)
    errors: list[str] = []
    warnings: list[str] = []

    missing = [f for f in REQUIRED if not (directory / f).is_file()]
    if missing:
        sys.exit(f"ERROR: {directory} is missing: {', '.join(missing)}")

    scene = load_scene(directory)
    cameras = [str(c) for c in (scene.get("cameras") or [])]
    zones = scene.get("zones") or {}
    if not cameras:
        errors.append("scene-config.yaml lists no cameras")
    if not zones:
        warnings.append("scene-config.yaml lists no zones; no zone events will be processed")

    urls = scene.get("sample_video_urls") or {}
    for camera in cameras:
        if not urls.get(camera) and not (directory / f"{camera}.mp4").is_file():
            errors.append(
                f"no video for camera '{camera}': add {directory.name}/{camera}.mp4 "
                "or a sample_video_urls entry"
            )

    zip_path = find_scene_zip(directory, scene)
    if zip_path is None:
        warnings.append(
            f"scene zip '{scene_zip_name(scene)}' not found; the stack starts without a scene. "
            f"Create it in the SceneScape UI, then run: make export-scene USE_CASE={args.name}"
        )
    else:
        exported = read_scene_json(zip_path)
        zip_cameras = {c.get("name") for c in exported.get("cameras", [])}
        zip_regions = {r.get("name") for r in exported.get("regions", [])}
        if exported.get("name", "").lower() != scene["scene_name"].lower():
            errors.append(
                f"scene_name '{scene['scene_name']}' does not match '{exported.get('name')}' in {zip_path.name}"
            )
        for camera in cameras:
            if camera not in zip_cameras:
                errors.append(f"camera '{camera}' is not in {zip_path.name} (has: {sorted(zip_cameras)})")
        for zone in zones:
            if zone not in zip_regions:
                errors.append(f"zone '{zone}' is not in {zip_path.name} (has: {sorted(zip_regions)})")
        for region in sorted(zip_regions - set(zones)):
            warnings.append(f"region '{region}' in {zip_path.name} has no zone type in scene-config.yaml")

    rules = yaml.safe_load((directory / "rules.yaml").read_text()) or {}
    rule_types = {
        (rule.get("trigger") or {}).get("zone_type")
        for rule in rules.get("rules") or []
        if rule.get("enabled", True)
    } - {None}
    for zone_type in sorted(rule_types - set(zones.values())):
        warnings.append(f"rules.yaml uses zone_type '{zone_type}' but no zone has that type")

    for message in warnings:
        print(f"  ! {message}")
    if errors:
        for message in errors:
            print(f"  ✗ {message}", file=sys.stderr)
        sys.exit(f"ERROR: use case '{args.name}' failed pre-flight checks")
    print(f"  ✓ use case '{args.name}' passed pre-flight checks")


def cmd_stage(args: argparse.Namespace) -> None:
    directory = usecase_dir(args.name)
    source = directory / scene_zip_name(load_scene(directory))
    if source.is_file():
        shutil.copy(source, WEBSERVER_DIR / source.name)
        print(f"  ✓ staged {source.name} -> {WEBSERVER_DIR}")


def cmd_sync_scene(args: argparse.Namespace) -> None:
    directory = usecase_dir(args.name)
    scene = load_scene(directory)
    zip_path = find_scene_zip(directory, scene)
    if zip_path is None:
        sys.exit(f"ERROR: scene zip '{scene_zip_name(scene)}' not found; run make export-scene first")
    exported = read_scene_json(zip_path)
    cameras = [c["name"] for c in exported.get("cameras", []) if c.get("name")]
    regions = [r["name"] for r in exported.get("regions", []) if r.get("name")]
    old_zones = scene.get("zones") or {}
    default_type = next(iter(old_zones.values()), "HIGH_VALUE")

    scene_config = directory / "scene-config.yaml"
    text = scene_config.read_text()
    for key, children in (
        ("cameras", [f"- {c}" for c in cameras]),
        ("zones", [f"{r}: {old_zones.get(r, default_type)}" for r in regions]),
    ):
        updated = replace_block(text, key, children)
        if updated is None:
            sys.exit(f"ERROR: no '{key}:' block in {scene_config}; add it and re-run")
        text = updated
    if scene.get("base_scene_zip"):
        exported_points = {r["name"]: r["points"] for r in exported.get("regions", []) if r.get("name")}
        text = replace_block(text, "zone_points", points_lines(exported_points)) or text
    scene_config.write_text(text)

    print(f"  ✓ synced {scene_config.relative_to(APP_DIR)} from {zip_path.name}")
    print(f"    cameras: {cameras}")
    for region in regions:
        note = "" if region in old_zones else "  (new: default type, edit if needed)"
        print(f"    zone: {region}: {old_zones.get(region, default_type)}{note}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    new = commands.add_parser("new", help="scaffold a use case from an existing one")
    new.add_argument("name")
    new.add_argument("--from", dest="source", default="retail")
    new.add_argument("--video")
    new.set_defaults(func=cmd_new)
    for name, func in (
        ("build-scene", cmd_build_scene),
        ("check", cmd_check),
        ("stage", cmd_stage),
        ("sync-scene", cmd_sync_scene),
    ):
        sub = commands.add_parser(name)
        sub.add_argument("name")
        sub.set_defaults(func=func)
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
