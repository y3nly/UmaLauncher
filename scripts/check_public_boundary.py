"""Validate that the public source tree and packaged executable stay public-only."""

from __future__ import annotations

import argparse
import hashlib
import subprocess
import sys
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]

GLOBALSIM_HASHES = {
    "GlobalSim-source.zip": "b2dadc1f64ffc91958673b1bbb710d23e2569121d83c12d61fa78ecfb92a0d4a",
    "umalauncher/_assets/globalsim/race_engine_rs_v2.exe":
        "3ede2afb58f1a232f06b3b3367725940798be698d6f8c13a144f6fd03b4daca8",
}

GLOBALSIM_FILES = {
    f"_assets/globalsim/{name}" for name in (
        "race_engine_rs_v2.exe", "v77-settings.json", "course_data.json",
        "opponent_archetypes.json", "stamina_requirements.json", "LICENSE", "NOTICE",
        "SOURCE.md", "licenses/mimalloc.txt", "licenses/mimalloc-rust.txt", "licenses/pacing-log.txt",
    )
}

REQUIRED_SOURCE_PATHS = {
    "GlobalSim-source.zip",
    "umalauncher/skill_globalsim.py",
    "umalauncher/grand_live.py",
    "build_global.bat",
    "umalauncher/_assets/icon/global/connected.ico",
    "umalauncher/_assets/icon/global/connecting.ico",
    "umalauncher/_assets/icon/global/default.ico",
    "umalauncher/_assets/trackblazer_scheduler/app.js",
    "umalauncher/_assets/trackblazer_scheduler/index.html",
    "umalauncher/_assets/trackblazer_scheduler/solver-browser.js",
    "umalauncher/_assets/trackblazer_scheduler/styles.css",
    "umalauncher/_assets/trackblazer_scheduler/vendor/glpk.js-5.0.0/glpk.wasm",
    "umalauncher/_assets/trackblazer_scheduler/vendor/glpk.js-5.0.0/index.js",
    "umalauncher/_assets/training_helper/index.html",
    *(f"umalauncher/{path}" for path in GLOBALSIM_FILES),
    "umalauncher/runtime_extensions.py",
    "umalauncher/threader_global.spec",
}

FORBIDDEN_SOURCE_PATHS = {
    ".github/workflows/private-app.yml",
    "build_private.bat",
    "scripts/sync_gm_advisor.py",
    "umalauncher/threader_private.spec",
    "build.bat",
    "build_jp.bat",
    "build_jp_steam.bat",
    "umalauncher/event_reward_parser.py",
    "umalauncher/global_runtime_hook.py",
    "umalauncher/jp_steam_runtime_hook.py",
    "umalauncher/presence_screens.py",
    "umalauncher/threader.spec",
    "umalauncher/threader_jp_steam.spec",
    "umalauncher/training_sim_worker.py",
}

FORBIDDEN_SOURCE_PREFIXES = (
    "cloudflare/",
    "tests/test_private_",
    "tests/test_gm_advisor_private",
    "tests/test_rl_model_updates",
    "umalauncher/umalauncher_private/",
    "umalauncher/_assets/icon/steam/",
    "umalauncher/external/",
    "umalauncher/umasim/",
    "umalauncher_private/",
)

# Check specific private implementation identifiers, including standalone UI
# fragments. Avoid a generic "prediction" check because
# the public adblock source legitimately contains that English word.
FORBIDDEN_SOURCE_TOKENS = (
    "gm_advisor",
    "gm_rl_live",
    "gm_rl_models",
    "gmturnadvisor",
    "bashin.app/rl",
    "event-observations",
    "ul_rl_model_feed_url",
    "ul_event_write_token",
    "gm_rl_offline",
    "recommendations-models",
    "rl-model-select",
    "modern-gm-rec",
    "modern-g1-odds",
    "modern-g1-win",
    "rl-dialog-backdrop",
    "rl-choice-badge",
    "ul_set_event_recommendation",
    "ul_clear_event_rewards",
    "gm_turn_recommendation",
    "rleventrecommendation",
    "ul_set_recommendations_toggle",
    "share_event_outcomes",
    "bundled_manifest.json",
    "event_statistics",
    "event_collection",
    "event_observer",
    "event_reward_parser",
    "_active_event_prediction",
    "sanitize_event_prediction",
    "display_event_reward_prediction",
    "ul_update_event_rewards",
    "predictionchoices",
    "appendchoiceprediction",
    "packet-prediction",
    "training_sim_worker",
    "attach_training_sim",
    "training_sim",
    "trainingsim",
    "trainingquality",
    "training_quality",
    "private_build",
    "umalauncher-private",
    "umalauncher_private",
)

SCANNED_SOURCE_SUFFIXES = {
    ".bat",
    ".cjs",
    ".css",
    ".html",
    ".js",
    ".json",
    ".md",
    ".mjs",
    ".py",
    ".spec",
    ".sql",
    ".toml",
    ".yaml",
    ".yml",
}

REQUIRED_ARCHIVE_MODULES = {
    "grand_live",
    "carrotjuicer",
    "skill_globalsim",
    "helper_table",
    "helper_table_elements",
    "helper_theme",
    "horsium",
    "mdb",
    "runtime_extensions",
    "steam",
    "training_tracker",
    "umaserver",
    "version",
}

REQUIRED_ARCHIVE_FILES = {
    "_assets/adblock_domains.json",
    "_assets/adblock_domains.txt",
    "_assets/icon/global/connected.ico",
    "_assets/icon/global/connecting.ico",
    "_assets/icon/global/default.ico",
    "_assets/trackblazer_scheduler/app.js",
    "_assets/trackblazer_scheduler/epithets.json",
    "_assets/trackblazer_scheduler/favicon.ico",
    "_assets/trackblazer_scheduler/index.html",
    "_assets/trackblazer_scheduler/races.json",
    "_assets/trackblazer_scheduler/solver-browser.js",
    "_assets/trackblazer_scheduler/styles.css",
    "_assets/trackblazer_scheduler/vendor/glpk.js-5.0.0/glpk.wasm",
    "_assets/trackblazer_scheduler/vendor/glpk.js-5.0.0/index.js",
    "_assets/training_helper/index.html",
    *GLOBALSIM_FILES,
    "selenium/webdriver/common/windows/selenium-manager.exe",
}

FORBIDDEN_ARCHIVE_MODULE_ROOTS = {
    "core",
    "gm_advisor",
    "gm_rl_models",
    "event_collection",
    "event_observer",
    "event_prediction",
    "event_statistics",
    "training_rows",
    "training_sim",
    "event_reward_parser",
    "external",
    "global_runtime_hook",
    "jp_steam_runtime_hook",
    "presence_screens",
    "race_data_parser",
    "screenstate_utils",
    "training_sim_worker",
    "translation",
    "umasim",
    "umalauncher_private",
    "vpn",
}

FORBIDDEN_ARCHIVE_FILE_PREFIXES = (
    "_assets/icon/steam/",
    "umasim/",
    "umalauncher_private/",
)

FORBIDDEN_ARCHIVE_FILES = {
    "_assets/umasim-cli.exe",
    "_assets/icon/connected.ico",
    "_assets/icon/connecting.ico",
    "_assets/icon/default.ico",
}


def _is_private_payload(path: str) -> bool:
    name = Path(path).name
    return (
        path.endswith((".npz", ".json.gz"))
        or name in {"event-write.key", "private_outcome_layout.cjs", "event_outcome_packet_notes.md", "create_version_private.py"}
    )


def _tracked_paths() -> set[str]:
    result = subprocess.run(
        ["git", "ls-files", "-z"],
        cwd=REPO_ROOT,
        check=True,
        capture_output=True,
    )
    return {
        name.decode("utf-8").replace("\\", "/").lower()
        for name in result.stdout.split(b"\0")
        if name
    }


def _failures_for_source() -> list[str]:
    tracked = _tracked_paths()
    failures: list[str] = []

    # Refresh the worker and its corresponding source together.
    for path, expected in GLOBALSIM_HASHES.items():
        if path.lower() in tracked:
            with (REPO_ROOT / path).open("rb") as file:
                if hashlib.file_digest(file, "sha256").hexdigest() != expected:
                    failures.append(f"GlobalSim distribution checksum mismatch: {path}")

    for path in sorted(REQUIRED_SOURCE_PATHS):
        if path.lower() not in tracked:
            failures.append(f"required public source path is missing: {path}")

    for path in sorted(FORBIDDEN_SOURCE_PATHS):
        if path.lower() in tracked:
            failures.append(f"private or retired source path is tracked: {path}")

    for path in sorted(tracked):
        if _is_private_payload(path) or path.startswith(FORBIDDEN_SOURCE_PREFIXES):
            failures.append(f"private or retired source path is tracked: {path}")

    checker_path = "scripts/check_public_boundary.py"
    for relative_path in sorted(tracked):
        if relative_path == checker_path:
            continue
        p = Path(relative_path)
        if p.suffix.lower() not in SCANNED_SOURCE_SUFFIXES and p.name != ".gitignore":
            continue

        absolute_path = REPO_ROOT / Path(relative_path)
        try:
            content = absolute_path.read_text(encoding="utf-8").lower()
        except UnicodeDecodeError:
            failures.append(f"expected text source is not UTF-8: {relative_path}")
            continue

        for token in FORBIDDEN_SOURCE_TOKENS:
            if token in content:
                failures.append(
                    f"private implementation token {token!r} is present in {relative_path}"
                )

    return failures


def _archive_contents(
    archive_path: Path,
) -> tuple[set[str], set[str], dict[str, set[str]]]:
    try:
        from PyInstaller.archive.readers import CArchiveReader
    except ImportError as exc:
        raise RuntimeError(
            "PyInstaller is required for --archive validation; install requirements.txt"
        ) from exc

    reader = CArchiveReader(str(archive_path))
    files = {name.replace("\\", "/").lower() for name in reader.toc}
    modules = {
        name.lower()
        for name, entry in reader.toc.items()
        if entry[-1] in {"m", "M", "s"}
    }
    private_asset_tokens: dict[str, set[str]] = {}

    for embedded_name in reader.toc:
        normalized_name = embedded_name.replace("\\", "/").lower()
        if not normalized_name.startswith("_assets/"):
            continue
        if Path(normalized_name).suffix not in {".css", ".html", ".js", ".json"}:
            continue

        payload = reader.extract(embedded_name).lower()
        matches = {
            token for token in FORBIDDEN_SOURCE_TOKENS if token.encode() in payload
        }
        if matches:
            private_asset_tokens[normalized_name] = matches

    for embedded_name, entry in reader.toc.items():
        if entry[-1] != "z":
            continue
        embedded = reader.open_embedded_archive(embedded_name)
        modules.update(name.lower() for name in embedded.toc)

    return files, modules, private_asset_tokens


def _has_module_root(module: str, root: str) -> bool:
    return module == root or module.startswith(f"{root}.")


def _failures_for_archive(archive_path: Path) -> list[str]:
    failures: list[str] = []
    if archive_path.name != "UmaLauncher-Global.exe":
        failures.append(
            "public artifact must be named UmaLauncher-Global.exe, "
            f"not {archive_path.name}"
        )
    if not archive_path.is_file():
        failures.append(f"public artifact is missing: {archive_path}")
        return failures

    files, modules, private_asset_tokens = _archive_contents(archive_path)

    for module in sorted(REQUIRED_ARCHIVE_MODULES):
        if module.lower() not in modules:
            failures.append(f"required public archive module is missing: {module}")

    for path in sorted(REQUIRED_ARCHIVE_FILES):
        if path.lower() not in files:
            failures.append(f"required public archive file is missing: {path}")

    for root in sorted(FORBIDDEN_ARCHIVE_MODULE_ROOTS):
        matches = sorted(
            module for module in modules if _has_module_root(module, root.lower())
        )
        if matches:
            failures.append(
                f"private or retired archive module root is present: {root} "
                f"({', '.join(matches[:3])})"
            )

    for path in sorted(files):
        if (
            _is_private_payload(path)
            or path in FORBIDDEN_ARCHIVE_FILES
            or path.startswith(FORBIDDEN_ARCHIVE_FILE_PREFIXES)
        ):
            failures.append(f"private or retired archive file is present: {path}")

    for path, tokens in sorted(private_asset_tokens.items()):
        failures.append(
            f"private implementation token is present in archived asset {path}: "
            f"{', '.join(sorted(tokens))}"
        )

    return failures


def _print_result(label: str, failures: list[str]) -> bool:
    if not failures:
        print(f"Public boundary check passed: {label}")
        return True

    print(f"Public boundary check failed: {label}", file=sys.stderr)
    for failure in failures:
        print(f"  - {failure}", file=sys.stderr)
    return False


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--archive",
        type=Path,
        help="also inspect a built PyInstaller one-file executable",
    )
    args = parser.parse_args()

    passed = _print_result("tracked source", _failures_for_source())
    if args.archive is not None:
        archive_path = args.archive
        if not archive_path.is_absolute():
            archive_path = REPO_ROOT / archive_path
        passed = _print_result(
            f"PyInstaller archive {archive_path.name}",
            _failures_for_archive(archive_path),
        ) and passed

    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
