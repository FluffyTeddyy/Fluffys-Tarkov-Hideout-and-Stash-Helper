import sys

if len(sys.argv) > 1 and sys.argv[1] == "--finish-update":  # exe edition: a new version installing itself
    from .exe_update import finish_update
    raise SystemExit(finish_update(sys.argv[2:]))

from .app import main

raise SystemExit(main())
