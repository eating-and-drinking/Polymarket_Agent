"""Follower service package."""

import importlib
import importlib.abc
import importlib.util
import sys
from types import ModuleType
from typing import Any, Optional

_PRIMARY_PACKAGE = __name__
_ALIAS_PACKAGE = "follower" if _PRIMARY_PACKAGE == "backend.follower" else "backend.follower"


class _FollowerAliasLoader(importlib.abc.Loader):
    def __init__(self, alias_package: str, target_package: str) -> None:
        self.alias_package = alias_package
        self.target_package = target_package

    def create_module(self, spec: Any) -> ModuleType:
        target_name = f"{self.target_package}{spec.name[len(self.alias_package):]}"
        module = importlib.import_module(target_name)
        sys.modules[spec.name] = module
        return module

    def exec_module(self, module: ModuleType) -> None:
        return None

    def get_code(self, fullname: str) -> Any:
        target_name = f"{self.target_package}{fullname[len(self.alias_package):]}"
        target_spec = importlib.util.find_spec(target_name)
        if target_spec is None or target_spec.loader is None:
            return None

        get_code = getattr(target_spec.loader, "get_code", None)
        if get_code is None:
            return None
        return get_code(target_name)

    def get_source(self, fullname: str) -> Optional[str]:
        target_name = f"{self.target_package}{fullname[len(self.alias_package):]}"
        target_spec = importlib.util.find_spec(target_name)
        if target_spec is None or target_spec.loader is None:
            return None

        get_source = getattr(target_spec.loader, "get_source", None)
        if get_source is None:
            return None
        return get_source(target_name)


class _FollowerAliasFinder(importlib.abc.MetaPathFinder):
    def __init__(self, alias_package: str, target_package: str) -> None:
        self.alias_package = alias_package
        self.target_package = target_package

    def find_spec(
        self,
        fullname: str,
        path: Optional[list[str]],
        target: Optional[ModuleType] = None,
    ) -> Optional[importlib.machinery.ModuleSpec]:
        prefix = f"{self.alias_package}."
        if not fullname.startswith(prefix):
            return None

        target_name = f"{self.target_package}{fullname[len(self.alias_package):]}"
        target_spec = importlib.util.find_spec(target_name)
        if target_spec is None:
            return None

        return importlib.util.spec_from_loader(
            fullname,
            _FollowerAliasLoader(self.alias_package, self.target_package),
            origin=target_spec.origin,
            is_package=target_spec.submodule_search_locations is not None,
        )


# 兼容 `python -m backend.follower.main` 与 `python -m follower.main` 混用时的子模块导入。
sys.modules.setdefault(_ALIAS_PACKAGE, sys.modules[_PRIMARY_PACKAGE])

_alias_finder = _FollowerAliasFinder(_ALIAS_PACKAGE, _PRIMARY_PACKAGE)
if not any(
    isinstance(finder, _FollowerAliasFinder)
    and finder.alias_package == _ALIAS_PACKAGE
    and finder.target_package == _PRIMARY_PACKAGE
    for finder in sys.meta_path
):
    sys.meta_path.insert(0, _alias_finder)
