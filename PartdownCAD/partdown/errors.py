# SPDX-License-Identifier: LGPL-2.1-or-later
class PartdownError(Exception):
    """A line that can't be built. The text goes to the person."""


class Unsupported(PartdownError):
    """A construction of the language that this program doesn't build yet."""
