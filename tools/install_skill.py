#!/usr/bin/env python3
"""Install, update, check or remove an Agent Skill in a target repository.

Generic: the skill is described by templates/<skill>/install.toml (or
--metadata). See README.md "導入・更新・削除" for the full contract.

  python3 tools/install_skill.py install   --target PATH --client both --mode copy --instructions claude,copilot [--dry-run]
  python3 tools/install_skill.py update    --target PATH [--dry-run]
  python3 tools/install_skill.py status    --target PATH
  python3 tools/install_skill.py check     --target PATH [--against-source]
  python3 tools/install_skill.py uninstall --target PATH [--dry-run]
  python3 tools/install_skill.py recover   --target PATH
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from skill_installer.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
