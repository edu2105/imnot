"""``python -m imnot``: the same CLI as the ``imnot`` script, for when the script is not on the PATH."""

from imnot.cli import cli

if __name__ == "__main__":
    cli(prog_name="imnot")
