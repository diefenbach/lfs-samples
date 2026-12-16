"""The view of the samples tab on the product management page."""

from typing import Any
from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth.mixins import PermissionRequiredMixin
from django.db import transaction
from django.http import HttpRequest, HttpResponse, HttpResponseBadRequest, HttpResponseRedirect
from django.urls import reverse
from django.utils.translation import gettext_lazy as _
from django.views.generic import TemplateView

from lfs.catalog.models import Product
from lfs.core.signals import product_changed
from lfs.manage.product_lists import offered_products
from lfs.manage.products.views import ProductTabMixin
from lfs.marketing import product_lists

from .models import ActivityState
from .models import IsSample
from .models import ProductSamplesRelation
from .utils import has_active_samples
from .utils import is_sample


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
