import argparse
import os
import sys
from gfr_curator.curator import GFRCurator
from gfr_curator.errors import CurationError
from gfr_curator.config import (
    load_user_config,
    is_configured,
    run_configurator,
    is_local_model,
    get_provider_info,
    save_config_dict,
    prompt_masked_key,
)
from rich.console import Console
from rich.panel import Panel
from rich.markup import escape

console = Console()

def resolve_api_key(model: str, key_arg: str = None) -> str:
    if key_arg:
        return key_arg
    if is_local_model(model):
        return None
    _, env_var, _ = get_provider_info(model)
    if os.environ.get(env_var):
        return os.environ.get(env_var)
    if os.environ.get("LLM_API_KEY"):
        return os.environ.get("LLM_API_KEY")
    # Only scan other provider keys when no specific model/provider was given
    if not model:
        for fallback_var in ("OPENROUTER_API_KEY", "DEEPSEEK_API_KEY", "GEMINI_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY"):
            if os.environ.get(fallback_var):
                return os.environ.get(fallback_var)
    return None

def _positive_int(value: str) -> int:
    try:
        parsed = int(value)
    except ValueError:
        parsed = 0
    if parsed <= 0:
        raise argparse.ArgumentTypeError(f"must be a positive integer number of seconds, got '{value}'")
    return parsed


def _looks_like_pdf(arg: str) -> bool:
    return arg.lower().endswith(".pdf") or (os.path.isfile(arg) and not arg.startswith("10."))


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="gfr-curate",
        description="Curate Gene Function Registry records from a publication DOI or local PDF.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Configuration:\n"
            "  Config file:  ~/.config/gfr-curator/config.env (permissions 0600)\n"
            "  Environment:  LLM_MODEL, GEMINI_API_KEY, OPENAI_API_KEY, ANTHROPIC_API_KEY,\n"
            "                LEGUMISTA_MCP_URL, GFR_DEBUG, GFR_LLM_TIMEOUT, GFR_LLM_RETRIES,\n"
            "                NCBI_API_KEY"
        ),
    )
    parser.add_argument("target", nargs="?", metavar="DOI_OR_PDF",
                        help="Digital Object Identifier of the publication, or a path to its PDF")
    parser.add_argument("--pdf", metavar="PATH",
                        help="Path to a local PDF file to use instead of fetching full text from the web")
    parser.add_argument("--model", metavar="MODEL",
                        help="LLM model identifier (e.g. gpt-4o, claude-sonnet-5-5, gemini/gemini-flash-lite-latest)")
    parser.add_argument("--key", metavar="API_KEY", help="API key for the selected model provider")
    parser.add_argument("--llm-timeout", metavar="SECS", type=_positive_int,
                        help="Timeout in seconds for LLM requests (default: 300 or GFR_LLM_TIMEOUT)")
    parser.add_argument("--debug", action="store_true",
                        help="Show detailed diagnostic and operational details as the program runs")
    mcp = parser.add_mutually_exclusive_group()
    mcp.add_argument("--use-mcp", dest="use_mcp", action="store_true", default=True,
                     help="Use Legumista MCP server (default: enabled)")
    mcp.add_argument("--no-mcp", dest="use_mcp", action="store_false",
                     help="Disable MCP server and run in classic direct API mode")
    parser.add_argument("--mcp-url", metavar="URL",
                        help="Custom Legumista MCP server endpoint (default: https://mcp.legumeinfo.org)")
    parser.add_argument("--configure", action="store_true",
                        help="Run interactive wizard to set or update default model & API credentials")
    parser.add_argument("--validate", metavar="FILE", help="Validate a YAML record draft against schema")
    return parser


def main(argv=None):
    # Load configuration from ~/.config/gfr-curator/config.env and local .env
    load_user_config()

    console.print(Panel.fit(
        "[bold cyan]LIS Gene Function Registry[/bold cyan]\n[italic]Automated Curation Tool[/italic]",
        border_style="cyan"
    ))

    parser = build_arg_parser()
    args = parser.parse_args(argv)
    debug = args.debug or os.environ.get("GFR_DEBUG", "").lower() in ("1", "true", "yes")

    # Offline validation does not require LLM setup
    if args.validate:
        from gfr_curator.validator import validate_yaml_file
        is_valid, _ = validate_yaml_file(args.validate, verbose=True, debug=debug)
        sys.exit(0 if is_valid else 1)

    if args.configure:
        run_configurator(out_console=console, is_initial=False)
        sys.exit(0)

    # Split the positional argument into DOI or PDF path
    doi = ""
    pdf_path = args.pdf
    if args.target:
        if not pdf_path and _looks_like_pdf(args.target):
            pdf_path = args.target
        else:
            doi = args.target

    # First-time launch wizard
    if not is_configured():
        run_configurator(out_console=console, is_initial=True)
        load_user_config()

    model = args.model or os.environ.get("LLM_MODEL") or os.environ.get("GFR_MODEL") or os.environ.get("GEMINI_MODEL")
    mcp_url = args.mcp_url or os.environ.get("LEGUMISTA_MCP_URL")

    # With a local PDF, GFRCurator validates the file and detects the DOI from it
    if not doi and not pdf_path:
        try:
            doi = console.input("\n[bold yellow]Enter the DOI of the paper to curate:[/bold yellow] ").strip()
        except KeyboardInterrupt:
            console.print("\n[bold red][!] Cancelled.[/bold red]")
            sys.exit(1)
        if not doi:
            console.print("[bold red][!] Error: No DOI provided. Exiting.[/bold red]")
            sys.exit(1)

    # Resolve API Key
    api_key = resolve_api_key(model, key_arg=args.key)
    if not api_key and not is_local_model(model):
        provider_name, env_var, url = get_provider_info(model)
        console.print(f"\n[bold red][!] An API Key ({env_var}) is required to run curation with {provider_name}.[/bold red]")
        if url:
            console.print(f"[dim]Key URL: {url}[/dim]")
        try:
            api_key = prompt_masked_key(f"{provider_name} API key ({env_var}): ", out_console=console)
        except (KeyboardInterrupt, EOFError):
            console.print("\nCancelled.")
            sys.exit(1)
        if not api_key:
            console.print("[bold red][!] Error: API Key is not set. Exiting.[/bold red]")
            sys.exit(1)

        # Save key for future runs
        try:
            save_config_dict({env_var: api_key})
        except Exception:
            pass

    curator_kwargs = dict(
        api_key=api_key,
        model=model,
        use_mcp=args.use_mcp,
        mcp_url=mcp_url,
        debug=debug,
        pdf_path=pdf_path,
    )
    if args.llm_timeout is not None:
        curator_kwargs["llm_timeout"] = args.llm_timeout
    curator = GFRCurator(doi, **curator_kwargs)
    try:
        curator.execute()
    except CurationError as e:
        console.print(f"\n[bold red][!] Error:[/bold red] {escape(str(e))}")
        if e.hint:
            console.print(f"[dim]{escape(e.hint)}[/dim]")
        sys.exit(1)
    except KeyboardInterrupt:
        console.print("\n[bold red][!] Cancelled.[/bold red]")
        sys.exit(130)

if __name__ == "__main__":
    main()


