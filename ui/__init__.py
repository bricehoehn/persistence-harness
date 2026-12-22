"""The window: a local web page for the owner to watch one life and write to it.

    python -m ui --life <life folder>       a life (live; sending mail and the PC switch work)
    python -m ui --data <data folder>       a finished test life, read-only

It listens on 127.0.0.1 only, reads the life's archive read-only, and changes
the life only through the owner's own functions (harness.owner): mail and the
PC switch. Nothing here is ever shown to the model."""
