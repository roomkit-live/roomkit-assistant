"""Offline suggestions. Each remote is an exact registry ID and endpoint.

Authentication hints belong only to these chosen endpoints. Blender Lab
distributes its bundle directly, so pin that release and its digest here.
Météo simple is not in the registry: its address identifies it.
"""

from roomkit_assistant.mcp_registry import Listing, Source


def _online(
    name: str,
    title: str,
    url: str,
    example: str,
    keywords: str,
    auth: str = "oauth2",
) -> Listing:
    return Listing(
        name, title, "", "", (Source("streamable_http", url, auth=auth),), example, keywords
    )


PICKS = (
    Listing(
        "projects.blender.org/lab/blender_mcp",
        "Blender",
        "Requires uv and the Blender MCP add-on. The server can run Python code in Blender.",
        "1.0.3",
        (
            Source(
                "stdio",
                "https://projects.blender.org/lab/blender_mcp/releases/download/"
                "v1.0.3/blender-1.0.3.mcpb",
                "d6fe04dd17767f7c7fb452142f1f0e6787db575db49f3976a166142683b5b97e",
            ),
        ),
        "Which objects in my 3D scene use this texture?",
        "3d scène rendu objets dessin animation local mcpb Blender Lab",
    ),
    _online(
        "com.notion/mcp",
        "Notion",
        "https://mcp.notion.com/mcp",
        "Find the decisions from our last meeting.",
        "documents pages notes réunion équipe compte rendu workspace",
    ),
    _online(
        "io.github.github/github-mcp-server",
        "GitHub",
        "https://api.githubcopilot.com/mcp/",
        "Which pull requests are waiting for my review?",
        "git dépôt revue code issues repository",
        "bearer",
    ),
    _online(
        "com.figma.mcp/mcp",
        "Figma",
        "https://mcp.figma.com/mcp",
        "What colors and spacing does this design use?",
        "prototype maquette interface design",
    ),
    _online(
        "app.linear/linear",
        "Linear",
        "https://mcp.linear.app/mcp/readonly",
        "Summarize the issues assigned to me.",
        "tasks tickets tâches projets read only",
    ),
    _online(
        "com.atlassian/atlassian-mcp-server",
        "Atlassian",
        "https://mcp.atlassian.com/v2/mcp",
        "Find the Confluence page linked to this Jira issue.",
        "projet équipe wiki ticket",
    ),
    _online(
        "co.huggingface/hf-mcp-server",
        "Hugging Face",
        "https://huggingface.co/mcp?login",
        "Find speech recognition models for French.",
        "AI modèles IA audio transcription",
    ),
    _online(
        "com.cloudflare.mcp/mcp",
        "Cloudflare Docs",
        "https://docs.mcp.cloudflare.com/mcp",
        "Look up the latest Workers limits.",
        "documentation workers web",
        "none",
    ),
    _online(
        "com.supabase/mcp",
        "Supabase",
        "https://mcp.supabase.com/mcp",
        "What tables are in this project?",
        "database base de données postgres SQL",
    ),
    _online(
        "com.stripe/mcp",
        "Stripe",
        "https://mcp.stripe.com",
        "Which invoices are still unpaid?",
        "billing paiements factures clients",
    ),
    Listing(
        "meteosimple.org/mcp",
        "Météo simple",
        "Covers Quebec only. Free, with no account.",
        "",
        (Source("streamable_http", "https://meteosimple.org/mcp"),),
        "How much snow will Saint-Sauveur get by Sunday?",
        "weather forecast warnings roads tides gas prices "
        "météo Québec prévisions avis neige routes marées fleuve essence bornes",
    ),
)
