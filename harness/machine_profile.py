"""Resource bounds for the first supported VM profile.

The host must also check its own ceilings and available resources before launch.
"""

from dataclasses import dataclass

MIN_CPUS, MAX_CPUS = 1, 8
MIN_MEMORY_MB, MAX_MEMORY_MB = 1024, 16_384


@dataclass(frozen=True, slots=True)
class MachineProfile:
    cpus: int
    memory_mb: int

    def __post_init__(self):
        self.validate()

    def validate(self) -> None:
        if type(self.cpus) is not int or not MIN_CPUS <= self.cpus <= MAX_CPUS:
            raise ValueError(f"machine_profile.cpus must be an integer in {MIN_CPUS}..{MAX_CPUS}.")
        if type(self.memory_mb) is not int or not MIN_MEMORY_MB <= self.memory_mb <= MAX_MEMORY_MB:
            raise ValueError(
                f"machine_profile.memory_mb must be an integer in {MIN_MEMORY_MB}..{MAX_MEMORY_MB}."
            )

    @classmethod
    def from_table(cls, table: object) -> "MachineProfile":
        if type(table) is not dict or table.keys() != {"cpus", "memory_mb"}:
            raise ValueError("machine_profile requires exactly cpus and memory_mb.")
        return cls(**table)
