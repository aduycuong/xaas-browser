import multiprocessing

from xaas_browser.main import main

if __name__ == "__main__":
    # The pair window runs in a spawned process: in the built app it starts this executable again, which must run the
    # child and not a second app.
    multiprocessing.freeze_support()
    main()
