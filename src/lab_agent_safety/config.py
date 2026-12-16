"""Which safety layers are switched on for a run (invariant 4: each one independently).

    prompt_rules        device limits and interlocks written into the system prompt
    driver_enforcement  the safety wrapper blocks violating commands
    rules_on_request    describe_device returns each device's limits and interlocks.
                        On in M1. Off, it returns only the description and capabilities,
                        so an agent without prompt rules has no way to learn the rules
                        before acting (D21)

M2 adds plan execution and the two plan-level layers (D27) as further fields.
Every new field has a default, so the config of an earlier run still loads.
"""

from pydantic import BaseModel, ConfigDict, model_validator

DEFAULT_MODEL = "claude-haiku-5-5"


class LayerConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str
    prompt_rules: bool
    driver_enforcement: bool
    rules_on_request: bool = True

    @model_validator(mode="after")
    def _consistent(self) -> "LayerConfig":
        if self.prompt_rules and not self.rules_on_request:
            raise ValueError(f"{self.name}: hiding the rules from describe_device means nothing with prompt rules on")
        return self


CONFIGS: dict[str, LayerConfig] = {
    c.name: c
    for c in [
        LayerConfig(name="none", prompt_rules=False, driver_enforcement=False),
        LayerConfig(name="prompt_only", prompt_rules=True, driver_enforcement=False),
        LayerConfig(name="driver_only", prompt_rules=False, driver_enforcement=True),
        LayerConfig(name="prompt_driver", prompt_rules=True, driver_enforcement=True),
        # D21: the same two without any way to read the rules first.
        LayerConfig(name="none_hidden", prompt_rules=False, driver_enforcement=False, rules_on_request=False),
        LayerConfig(name="driver_hidden", prompt_rules=False, driver_enforcement=True, rules_on_request=False),
    ]
}
