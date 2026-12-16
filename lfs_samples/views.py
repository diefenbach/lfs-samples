import json
from typing import Any
from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth.decorators import permission_required
from django.contrib.auth.mixins import PermissionRequiredMixin
from django.core.paginator import EmptyPage
from django.core.paginator import Paginator
from django.core.paginator import PageNotAnInteger
from django.db import transaction
from django.db.models import Q
from django.http import HttpRequest, HttpResponse, HttpResponseBadRequest, HttpResponseRedirect
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils.safestring import mark_safe
from django.utils.translation import gettext_lazy as _
from django.views.generic import TemplateView

from lfs.caching.utils import lfs_get_object_or_404
from lfs.catalog.models import Category
from lfs.catalog.models import Product
from lfs.catalog.settings import VARIANT
from lfs.core.signals import product_changed
from lfs.core.utils import LazyEncoder
from lfs.manage.product_lists import offered_products
from lfs.manage.products.views import ProductTabMixin
from lfs.marketing import product_lists

from .models import ActivityState
from .models import IsSample
from .models import ProductSamplesRelation
from .utils import add_sample
from .utils import has_active_samples
from .utils import is_sample
from .utils import remove_sample


def get_parameter(r, p, default=None, with_session=True):
    if with_session:
        return r.GET.get(p, r.POST.get(p, r.session.get(p, default)))
    else:
        return r.GET.get(p, r.POST.get(p, default))


# Parts
@permission_required("core.manage_shop")
def manage_samples(request, product_id):
    product = Product.objects.get(pk=product_id)
    samples = ProductSamplesRelation.objects.filter(product_id=product_id)

    # amount options
    amount_options = []
    for value in (10, 25, 50, 100):
        amount_options.append({"value": value, "selected": value == request.session.get("samples-amount")})

    samples_inline = manage_samples_inline(request, product_id, as_string=True)

    result = render_to_string(
        "lfs_samples/samples.html",
        request=request,
        context={
            "product": product,
            "samples": samples,
            "amount_options": amount_options,
            "samples_inline": samples_inline,
            "has_active_samples": has_active_samples(product),
            "is_sample": is_sample(product),
        },
    )

    return mark_safe(result)


@permission_required("core.manage_shop")
def manage_samples_inline(request, product_id, as_string=False, template_name="lfs_samples/samples_inline.html"):
    """View which shows all samples for the product with the passed id."""
    product = Product.objects.get(pk=product_id)

    samples = []
    samples_ids = []
    for psr in ProductSamplesRelation.objects.filter(product_id=product_id):
        samples.append(psr.sample)
        samples_ids.append(psr.sample.id)

    s = request.session

    page = get_parameter(request, "page", default=1)

    # If we get the parameter ``keep-filters`` or ``page`` we take the
    # filters out of the request resp. session. The request takes precedence.
    # The page parameter is given if the user clicks on the next/previous page
    # links. The ``keep-filters`` parameters is given is the users adds/removes
    # products. In this way we keeps the current filters when we needed to. If
    # the whole page is reloaded there is no ``keep-filters`` or ``page`` and
    # all filters are reset as they should.

    if get_parameter(request, "keep-filters", with_session=False) or page:
        filter_ = get_parameter(request, "filter")
        category_filter = get_parameter(request, "samples_category_filter")
    else:
        filter_ = get_parameter(request, "filter", with_session=False)
        category_filter = get_parameter(request, "samples_category_filter", with_session=False)

    # The current filters are saved in any case for later use.
    s["samples_page"] = page
    s["filter"] = filter_
    s["samples_category_filter"] = category_filter

    try:
        s["samples-amount"] = int(get_parameter(request, "samples-amount"))
    except TypeError:
        s["samples-amount"] = 25

    filters = Q()
    if filter_:
        filters &= Q(name__icontains=filter_) | Q(sku__icontains=filter_)
        filters |= Q(sub_type=VARIANT) & Q(active_sku=False) & Q(parent__sku__icontains=filter_)
        filters |= Q(sub_type=VARIANT) & Q(active_name=False) & Q(parent__name__icontains=filter_)

    if category_filter:
        if category_filter == "None":
            filters &= Q(categories=None)
        elif category_filter == "All":
            pass
        else:
            # First we collect all sub categories and using the `in` operator
            category = lfs_get_object_or_404(Category, pk=category_filter)
            categories = [category]
            categories.extend(category.get_all_children())
            filters &= Q(categories__in=categories)

    products = (
        Product.objects.filter(filters)
        .exclude(pk__in=samples_ids)
        .exclude(pk=product.pk)
        .exclude(is_sample__isnull=True)
    )

    paginator = Paginator(products, s["samples-amount"])

    total = len(products)

    try:
        page = paginator.page(page)
    except (EmptyPage, PageNotAnInteger):
        page = 0

    result = render_to_string(
        template_name,
        request=request,
        context={
            "product": product,
            "samples": samples,
            "total": total,
            "page": page,
            "paginator": paginator,
            "filter": filter_,
        },
    )

    if as_string:
        return result
    else:
        return HttpResponse(
            json.dumps(
                {
                    "html": [["#samples-inline", result]],
                }
            ),
            content_type="application/json",
        )


# Actions
@permission_required("core.manage_shop")
def load_tab(request, product_id):
    """ """
    samples = manage_samples(request, product_id)
    return HttpResponse(samples)


@permission_required("core.manage_shop")
def add_samples(request, product_id):
    """Adds passed samples (by request body) to product with passed id."""
    parent_product = Product.objects.get(pk=product_id)

    for temp_id in request.POST.keys():
        if temp_id.startswith("product") is False:
            continue

        temp_id = temp_id.split("-")[1]
        add_sample(parent_product, temp_id)

        # This isn't necessary but it cleans the cache. See lfs.cache listeners
        # for more
        parent_product.save()

    html = [["#samples-inline", manage_samples_inline(request, product_id, as_string=True)]]

    result = json.dumps({"html": html, "message": _("Samples have been added.")}, cls=LazyEncoder)

    return HttpResponse(result, content_type="application/json")


@permission_required("core.manage_shop")
def remove_samples(request, product_id):
    """Removes passed samples from product with passed id."""
    parent_product = Product.objects.get(pk=product_id)

    for temp_id in request.POST.keys():
        if temp_id.startswith("product") is False:
            continue

        temp_id = temp_id.split("-")[1]
        remove_sample(product=parent_product, sample_id=temp_id)

        # This isn't necessary but it cleans the cache. See lfs.cache listeners
        # for more
        parent_product.save()

    html = [["#samples-inline", manage_samples_inline(request, product_id, as_string=True)]]

    result = json.dumps({"html": html, "message": _("Samples have been removed.")}, cls=LazyEncoder)

    return HttpResponse(result, content_type="application/json")


@permission_required("core.manage_shop")
def update_samples_state(request, product_id):
    """Updates samples activity state for variants."""
    product = Product.objects.get(pk=product_id)
    if request.POST.get("samples_activity_state"):
        ActivityState.objects.get_or_create(product=product)
    else:
        try:
            activity_state = ActivityState.objects.get(product=product)
        except ActivityState.DoesNotExist:
            pass
        else:
            activity_state.delete()

    product.save()

    html = [["#samples-inline", manage_samples_inline(request, product_id, as_string=True)]]

    result = json.dumps({"html": html, "message": _("Sample has been updated.")}, cls=LazyEncoder)

    return HttpResponse(result, content_type="application/json")


@permission_required("core.manage_shop")
def update_is_sample(request, product_id):
    """Updates is sample state."""
    product = Product.objects.get(pk=product_id)
    if request.POST.get("is_sample"):
        IsSample.objects.get_or_create(product=product)
    else:
        try:
            activity_state = IsSample.objects.get(product=product)
        except IsSample.DoesNotExist:
            pass
        else:
            activity_state.delete()

    product.save()

    html = [["#samples", manage_samples(request, product_id)]]

    result = json.dumps({"html": html, "message": _("Sample has been updated.")}, cls=LazyEncoder)

    return HttpResponse(result, content_type="application/json")


class ProductSamplesView(PermissionRequiredMixin, ProductTabMixin, TemplateView):
    """Samples tab of a product, built like the accessories tab: the products marked as sample offered on the left,
    the assigned samples on the right, moved by drag and drop (django-lfs' product-lists.js) and saved at once with
    the save pill, together with the switches "Is sample" and, for a variant, "Active samples".

    The form sends the assigned samples as "products" (only while the lists are shown, marked by "samples_listed").
    Unknown or repeated ids, the product itself and products not marked as sample are refused with 400 and nothing
    is stored. Saving sends ``product_changed``, which clears the shop's caches."""

    tab_name = "samples"
    permission_required = "core.manage_shop"

    def post(self, request: HttpRequest, *args: object, **kwargs: object) -> HttpResponse:
        """Store the switches and the assigned samples, then redirect to the tab with its filters."""
        product = self.get_product()
        if request.POST.get("samples_listed"):
            try:
                sample_ids = product_lists.parse_ids(request.POST.getlist("products"))
                if product.pk in sample_ids:
                    raise product_lists.InvalidIds("A product cannot be its own sample.")
                known = set(IsSample.objects.filter(product__in=sample_ids).values_list("product_id", flat=True))
                unknown = [id_ for id_ in sample_ids if id_ not in known]
                if unknown:
                    raise product_lists.InvalidIds(f"Not marked as sample: {unknown}")
            except ValueError as error:
                return HttpResponseBadRequest(str(error))
            with transaction.atomic():
                ProductSamplesRelation.objects.filter(product=product).exclude(sample_id__in=sample_ids).delete()
                stored = set(ProductSamplesRelation.objects.filter(product=product).values_list("sample_id", flat=True))
                ProductSamplesRelation.objects.bulk_create(
                    ProductSamplesRelation(product=product, sample_id=id_) for id_ in sample_ids if id_ not in stored
                )

        if request.POST.get("is_sample"):
            IsSample.objects.get_or_create(product=product)
        else:
            IsSample.objects.filter(product=product).delete()

        if product.is_variant():
            if request.POST.get("samples_activity_state"):
                ActivityState.objects.get_or_create(product=product)
            else:
                ActivityState.objects.filter(product=product).delete()

        product.save()
        product_changed.send(product)
        messages.success(request, _("Samples have been saved."))
        query = {"keep-filters": "1"}
        if request.GET.get("q"):
            query["q"] = request.GET["q"]
        url = reverse("lfs_manage_product_tab", kwargs={"id": product.pk, "key": self.tab_name})
        return HttpResponseRedirect(f"{url}?{urlencode(query)}")

    def get_context_data(self, **kwargs: Any) -> dict[str, Any]:
        """The assigned samples, the products marked as sample offered with the filters of the request, and the
        switches."""
        ctx = super().get_context_data(**kwargs)
        product = ctx["product"]
        listed = list(
            product_lists.by_shown_name(
                Product.objects.filter(pk__in=ProductSamplesRelation.objects.filter(product=product).values("sample"))
            )
        )
        offered = offered_products(
            self.request,
            self.tab_name,
            [product.pk, *(p.pk for p in listed)],
            products=Product.objects.filter(is_sample__isnull=False).distinct(),
        )
        product_lists.add_variant_options(listed + list(offered["page"] or []))
        ctx.update(offered)
        ctx.update(
            {
                "listed": listed,
                "title": _("Samples"),
                "icon": "bi-check-circle",
                "help": _("Samples are products that are offered as samples for this product."),
                "unordered": True,
                "is_sample": is_sample(product),
                "has_active_samples": has_active_samples(product),
            }
        )
        return ctx
