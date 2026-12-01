"""语言注册表：加载 `languages/*.yaml`，按文件特征识别项目语言。

M2 只做"加载 + 识别 + 取命令"；工具链探测与未知语言沉淀在 M4。
"""

from __future__ import annotations

import fnmatch
from pathlib import Path

import yaml

from devagent.errors import ConfigError
from devagent.lang.models import LanguageConfig

DEFAULT_LANG_DIR = Path(__file__).resolve().parents[3] / "languages"


class LanguageRegistry:
    def __init__(self, configs: dict[str, LanguageConfig]) -> None:
        self._configs = configs

    # ------------------------------------------------------------------ #
    @classmethod
    def load(cls, directory: Path | None = None) -> LanguageRegistry:
        target = directory or DEFAULT_LANG_DIR
        configs: dict[str, LanguageConfig] = {}
        if not target.exists():
            return cls(configs)
        for path in sorted(target.glob("*.yaml")):
            try:
                raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
                config = LanguageConfig.model_validate(raw)
            except (yaml.YAMLError, ValueError) as exc:
                raise ConfigError(f"语言配置非法: {path.name}: {exc}") from exc
            configs[config.id] = config
        return cls(configs)

    def get(self, language_id: str | None) -> LanguageConfig | None:
        if not language_id:
            return None
        return self._configs.get(language_id)

    def all(self) -> list[LanguageConfig]:
        return [self._configs[key] for key in sorted(self._configs)]

    def ids(self) -> list[str]:
        return sorted(self._configs)

    # ------------------------------------------------------------------ #
    def detect(self, workspace: Path) -> LanguageConfig | None:
        """按 detect glob 匹配文件，命中最多的语言胜出。

        并列时按配置 id 字典序，保证结果稳定（不依赖文件系统顺序）。
        """
        scores: dict[str, int] = {}
        files = [
            path.relative_to(workspace).as_posix()
            for path in workspace.rglob("*")
            if path.is_file()
            and not any(part.startswith(".") or part in {"node_modules", "target", "build", "dist"}
                        for part in path.relative_to(workspace).parts)
        ]
        for config in self._configs.values():
            score = 0
            for pattern in config.detect:
                score += sum(1 for name in files if fnmatch.fnmatch(name, pattern))
                if score == 0 and (workspace / pattern).exists():
                    score += 1
            if score:
                scores[config.id] = score
        if not scores:
            return None
        best = sorted(scores.items(), key=lambda item: (-item[1], item[0]))[0][0]
        return self._configs[best]
