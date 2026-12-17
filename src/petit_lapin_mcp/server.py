"""Free local stdio MCP wrapper. No network, model, or billing calls."""
from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from . import core

mcp = FastMCP("Petit Lapin")
READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False,
                            idempotentHint=True, openWorldHint=False)

@mcp.tool(annotations=READ_ONLY, structured_output=True)
def challenge_decision(request: core.EvidenceRequest) -> dict[str, object]:
    """Find gaps in caller-declared support, counterevidence, and falsifiers.
    This tool does not inspect sources, judge truth, or authorize actions.
    """
    return core.challenge_decision(request)

@mcp.tool(annotations=READ_ONLY, structured_output=True)
def check_authority(request: core.AuthorityRequest) -> dict[str, object]:
    """Compare a proposed action with one caller-declared CF-KYA grant.
    This tool does not check signatures, identities, revocation feeds, or approvals.
    """
    return core.check_authority(request)

def main() -> None:
    mcp.run(transport="stdio")

if __name__ == "__main__":
    main()
