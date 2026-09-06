"""Routers split out of `build_app()`.

`build_app()` grew to hold every route as a closure over `settings` and
`service`, which made it a single 3000-line function nobody could change without
touching. The way out is one router at a time, starting with the groups that
depend on the least.

Two rules keep the move safe, both learned from what the access matrix found:

* Dependencies are resolved by function identity. A router must import the gate
  it needs, never define its own -- `admin_auth` is `Depends(account_auth)`, and
  a second `account_auth` object silently disables the role check.
* Registration order decides which route wins. Literal paths (`/api/.../latest`)
  must be mounted before the parameterised ones that would swallow them, and the
  failure is a 200 with the wrong body, not a 404.

`tests/test_auth_matrix.py` pins both.
"""

from __future__ import annotations
