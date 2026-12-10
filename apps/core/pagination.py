from django.core.paginator import Paginator


def paginate(request, items, *, size=25):
    return Paginator(items, size).get_page(request.GET.get("page"))
