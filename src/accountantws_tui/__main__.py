import sys


def main() -> None:
    """No arguments: the interactive TUI. Any arguments: the headless CLI."""
    if len(sys.argv) > 1:
        from .cli import main as cli_main

        raise SystemExit(int(cli_main(sys.argv[1:])))
    from .app import AccountantWsApp

    AccountantWsApp().run()


if __name__ == "__main__":
    main()
