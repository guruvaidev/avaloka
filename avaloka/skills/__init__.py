"""Skills: declarative analyses above the recipe library (docs/design/1.7-ANALYSIS-SKILLS.md).

A skill is a ``SKILL.md`` file under ``avaloka/skills/<domain>/<name>/``: YAML
front matter over closed vocabularies (:mod:`avaloka.skills.schema`) and five
fixed body sections. The planner reads the front matter; a person reads the
body. Nothing here runs a skill: the loader parses, validates and resolves.
"""

from .schema import (  # noqa: F401
    Skill, SkillError, Resolution, discover, load_skill, parse_skill, resolve, validate,
)
