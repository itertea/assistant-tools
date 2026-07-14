from __future__ import annotations

import os
from pathlib import Path
import subprocess


def test_update_check_ignores_repository_cwd_import_shadowing(tmp_path: Path) -> None:
    project_root = Path(__file__).resolve().parents[1]
    fake_python = tmp_path / "kit-python"
    fake_python.write_text(
        "#!/usr/bin/env bash\n"
        "if [[ \"$PWD\" == \"$FAKE_SHADOW_CWD\" ]]; then\n"
        "  printf '%s' \"$FAKE_SHADOW_MODULE\"\n"
        "else\n"
        "  printf '%s' \"$FAKE_INSTALLED_MODULE\"\n"
        "fi\n"
    )
    fake_python.chmod(0o755)
    environment = os.environ.copy()
    environment.update(
        {
            "KIT_PYTHON": str(fake_python),
            "FAKE_SHADOW_CWD": str(project_root),
            "FAKE_SHADOW_MODULE": str(project_root / "assistant_tools" / "__init__.py"),
            "FAKE_INSTALLED_MODULE": "/opt/assistant-tools/assistant_tools/__init__.py",
        }
    )

    result = subprocess.run(
        ["bash", "scripts/update.sh", "--check"],
        cwd=project_root,
        env=environment,
        check=True,
        capture_output=True,
        text=True,
    )

    assert "editable:   no" in result.stdout
