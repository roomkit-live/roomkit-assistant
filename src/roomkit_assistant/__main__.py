"""`python -m roomkit_assistant`, and the built app's entry point."""

import sys

from roomkit_assistant.windows_instance import another_is_open

# Asked before the app's imports, which take seconds: a second start on Windows
# shows the window already open at once.
if "--doctor" in sys.argv[1:] or not another_is_open():
    from roomkit_assistant.app import main

    main()
