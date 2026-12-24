"""The processors and memory of a run's own computer.

These bounds are those of the virtual machine itself (vm/start.ps1 has the same). How much of it
there is on this PC is read anew each time (startwindow.this_pc): the page offers no more than that,
and a run that was brought from a bigger PC still reads here, so that its owner can lower it.
"""

from dataclasses import dataclass

MIN_CPUS, MAX_CPUS = 1, 255
MIN_MEMORY_MB, MAX_MEMORY_MB = 1024, 4_194_304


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
