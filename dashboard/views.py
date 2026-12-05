"""from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import render

from .navigation import SECTIONS

MARKET_SLUGS = {"forex", "crypto", "stocks", "commodities", "indices"}


@login_required
def overview(request):
    return render(request, "dashboard/overview.html", {"active": "overview", "section": SECTIONS["overview"]})


@login_required
def section(request, slug):
    item = SECTIONS.get(slug)
    if item is None or slug == "overview":
        raise Http404("Unknown section")
    context = {"active": slug, "section": item}
    if slug in MARKET_SLUGS:
        context["market"] = slug
        return render(request, "dashboard/market.html", context)
    if slug == "central-intelligence":
        return render(request, "dashboard/central.html", context)
    if slug == "ai-chatbot":
      
       return render(request, "dashboard/chat.html", context)
    if  slug == "market-scanner":
        return render(request, "dashboard/scanner.html", context)

    if slug == "signals":
        return render(request, "dashboard/signals.html", context)
    if slug == "risk":
        return render(request, "dashboard/risk.html", context)
    if slug == "positions":
        return render(request, "dashboard/positions.html", context)
    if slug == "journal":
        return render(request, "dashboard/journal.html", context)
    if slug == "backtesting":
        return render(request, "dashboard/backtesting.html", context)
    return render(request, "dashboard/section.html", context)"""

from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import render

from .navigation import SECTIONS

MARKET_SLUGS = {"forex", "crypto", "stocks", "commodities", "indices"}
SECTION_TEMPLATES = {
    "central-intelligence": "dashboard/central.html",
    "ai-chatbot": "dashboard/chat.html",
    "market-scanner": "dashboard/scanner.html",
    "signals": "dashboard/signals.html",
    "risk": "dashboard/risk.html",
    "positions": "dashboard/positions.html",
    "journal": "dashboard/journal.html",
    "backtesting": "dashboard/backtesting.html",
    "bots": "dashboard/bots.html",
        "integrations": "dashboard/integrations.html",
    "ai-performance": "dashboard/ai_performance.html",
}


@login_required
def overview(request):
    return render(request, "dashboard/overview.html", {"active": "overview", "section": SECTIONS["overview"]})


@login_required
def section(request, slug):
    item = SECTIONS.get(slug)
    if item is None or slug == "overview":
        raise Http404("Unknown section")
    context = {"active": slug, "section": item}
    if slug in MARKET_SLUGS:
        context["market"] = slug
        return render(request, "dashboard/market.html", context)
    return render(request, SECTION_TEMPLATES.get(slug, "dashboard/section.html"), context)   