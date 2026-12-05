from .navigation import grouped_nav


def navigation(request):
    return {"nav_groups": grouped_nav()}