"""The add-on registers its "Samples" tab on the product management page; django-lfs serves it under /manage/, so
the shop does not include the add-on's URLs for it. The tab picks samples like django-lfs' accessories tab: the
products marked as sample are offered on the left (searched, filtered and loaded page by page while scrolled), the
assigned samples are on the right, and one form saves them together with the switches "Is sample" and, for a
variant, "Active samples"."""

import re

import pytest
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.urls import reverse
from django.utils import translation

from lfs.catalog.models import Product
from lfs.catalog.settings import PRODUCT_WITH_VARIANTS, VARIANT
from lfs_samples.models import ActivityState, IsSample, ProductSamplesRelation


@pytest.fixture
def admin_client(client, db):
    call_command("lfs_init")
    client.force_login(get_user_model().objects.create_superuser("admin", "admin@example.com", "x"))
    return client


def make_product(name: str = "Board", **fields: object) -> Product:
    fields = {"price": 10, "active": True, **fields}
    return Product.objects.create(name=name, slug=name.lower().replace(" ", "-"), sku=name, **fields)


def make_sample(name: str, **fields: object) -> Product:
    sample = make_product(name, **fields)
    IsSample.objects.create(product=sample)
    return sample


def tab_url(product: Product) -> str:
    return f"/manage/product/{product.pk}/tabs/samples/"


def ids_in(content: str, tbody_id: str) -> list[int]:
    """The ids of the product rows in the tbody with the given id, in their order."""
    body = re.search(rf'<tbody id="{tbody_id}".*?</tbody>', content, re.S)
    return [int(id_) for id_ in re.findall(r'<tr data-id="(\d+)"', body.group(0))] if body else []


def offered(content: str) -> list[int]:
    return ids_in(content, "products-table")


def picked(content: str) -> list[int]:
    return ids_in(content, "sortable-table")


def save(client, product: Product, samples: list[Product | int], **fields: str):
    data = {"samples_listed": "1", "products": [getattr(s, "pk", s) for s in samples], **fields}
    return client.post(tab_url(product), data)


def test_samples_tab_is_listed_and_its_form_posts_to_the_tab_under_manage(admin_client):
    product = make_product()

    data_page = admin_client.get(reverse("lfs_manage_product_data", args=[product.pk])).content.decode()
    samples_page = admin_client.get(tab_url(product)).content.decode()

    assert f'href="{tab_url(product)}"' in data_page
    assert 'id="samples-content"' in samples_page
    assert re.search(rf'<form id="product-list-form"[^>]*action="{tab_url(product)}"', samples_page)


def test_only_products_marked_as_sample_and_not_assigned_are_offered(admin_client):
    product = make_product()
    make_product("Plain product")
    assigned = make_sample("Assigned")
    free = make_sample("Free")
    ProductSamplesRelation.objects.create(product=product, sample=assigned)

    content = admin_client.get(tab_url(product)).content.decode()

    assert offered(content) == [free.pk]
    assert picked(content) == [assigned.pk]


def test_the_offered_samples_are_searched_by_name_and_sku(admin_client):
    product = make_product()
    oak = make_sample("Oak")
    make_sample("Pine")

    content = admin_client.get(tab_url(product), {"filter": "oa"}).content.decode()

    assert offered(content) == [oak.pk]


def test_inactive_samples_are_offered_only_with_the_active_switch_off(admin_client):
    product = make_product()
    active = make_sample("Active")
    inactive = make_sample("Inactive", active=False)

    switched_on = admin_client.get(tab_url(product)).content.decode()
    switched_off = admin_client.get(tab_url(product), {"samples_only_active": "0"}).content.decode()

    assert offered(switched_on) == [active.pk]
    assert offered(switched_off) == [active.pk, inactive.pk]


def test_the_offered_samples_load_the_next_page_when_scrolled(admin_client):
    product = make_product()
    samples = [make_sample(f"Sample {number:02}") for number in range(51)]

    first = admin_client.get(tab_url(product)).content.decode()
    second = admin_client.get(tab_url(product), {"page": 2, "keep-filters": 1}).content.decode()

    assert offered(first) == [s.pk for s in samples[:50]]
    assert f'hx-get="{tab_url(product)}?page=2&amp;keep-filters=1"' in first
    assert offered(second) == [samples[50].pk]
    assert "page=3" not in second


def test_the_next_page_keeps_the_search(admin_client):
    product = make_product()
    oaks = [make_sample(f"Oak {number:02}") for number in range(51)]
    make_sample("Pine")

    admin_client.get(tab_url(product), {"filter": "oak"})
    second = admin_client.get(tab_url(product), {"page": 2, "keep-filters": 1}).content.decode()

    assert offered(second) == [oaks[50].pk]


def test_saving_adds_and_removes_samples(admin_client):
    product = make_product()
    kept, removed, added = make_sample("Kept"), make_sample("Removed"), make_sample("Added")
    ProductSamplesRelation.objects.create(product=product, sample=kept)
    ProductSamplesRelation.objects.create(product=product, sample=removed)

    response = save(admin_client, product, [kept, added])

    assert response.status_code == 302
    assert response["Location"] == f"{tab_url(product)}?keep-filters=1"
    assert set(ProductSamplesRelation.objects.filter(product=product).values_list("sample", flat=True)) == {
        kept.pk,
        added.pk,
    }
    assert picked(admin_client.get(response["Location"]).content.decode()) == [added.pk, kept.pk]


def test_saving_with_an_empty_list_removes_all_samples(admin_client):
    product = make_product()
    ProductSamplesRelation.objects.create(product=product, sample=make_sample("Sample"))

    save(admin_client, product, [])

    assert not ProductSamplesRelation.objects.exists()


@pytest.mark.parametrize("kind", ["not a sample", "unknown", "repeated", "the product itself", "not an id"])
def test_invalid_samples_are_refused_and_nothing_is_stored(admin_client, kind):
    product = make_product()
    stored = make_sample("Stored")
    ProductSamplesRelation.objects.create(product=product, sample=stored)
    sample = make_sample("Sample")
    ids = {
        "not a sample": [sample.pk, make_product("Plain").pk],
        "unknown": [sample.pk, 99999],
        "repeated": [sample.pk, sample.pk],
        "the product itself": [sample.pk, product.pk],
        "not an id": [sample.pk, "x"],
    }[kind]

    response = save(admin_client, product, ids, is_sample="on")

    assert response.status_code == 400
    assert list(ProductSamplesRelation.objects.values_list("sample", flat=True)) == [stored.pk]
    assert not IsSample.objects.filter(product=product).exists()


def test_the_is_sample_switch_marks_and_unmarks_the_product(admin_client):
    product = make_product()

    save(admin_client, product, [], is_sample="on")
    marked = IsSample.objects.filter(product=product).exists()
    admin_client.post(tab_url(product), {})
    unmarked = not IsSample.objects.filter(product=product).exists()

    assert marked and unmarked


def test_a_sample_shows_no_lists_and_saving_it_keeps_its_samples(admin_client):
    """A product that is a sample shows only the switches, so its form sends no list; saving must not take that for
    an empty one."""
    product = make_sample("Sample product")
    other = make_sample("Other")
    ProductSamplesRelation.objects.create(product=product, sample=other)

    content = admin_client.get(tab_url(product)).content.decode()
    admin_client.post(tab_url(product), {"is_sample": "on"})

    assert 'name="is_sample"' in content
    assert 'id="products-table"' not in content
    assert list(ProductSamplesRelation.objects.values_list("sample", flat=True)) == [other.pk]


def test_the_active_samples_switch_is_stored_for_a_variant(admin_client):
    parent = make_product("Parent", sub_type=PRODUCT_WITH_VARIANTS)
    variant = make_product("Variant", sub_type=VARIANT, parent=parent)

    content = admin_client.get(tab_url(variant)).content.decode()
    save(admin_client, variant, [], samples_activity_state="on")
    switched_on = ActivityState.objects.filter(product=variant).exists()
    save(admin_client, variant, [])
    switched_off = not ActivityState.objects.filter(product=variant).exists()

    assert 'name="samples_activity_state"' in content
    assert switched_on and switched_off


def test_a_product_that_is_no_variant_has_no_active_samples_switch(admin_client):
    product = make_product()

    content = admin_client.get(tab_url(product)).content.decode()
    save(admin_client, product, [], samples_activity_state="on")

    assert 'name="samples_activity_state"' not in content
    assert not ActivityState.objects.exists()


def test_a_user_without_the_right_to_manage_the_shop_cannot_save_samples(client, db):
    call_command("lfs_init")
    product = make_product()
    sample = make_sample("Sample")
    client.force_login(get_user_model().objects.create_user("customer", "customer@example.com", "x"))

    response = save(client, product, [sample])

    assert response.status_code == 403
    assert not ProductSamplesRelation.objects.exists()


def test_the_tab_shows_its_texts_in_german(admin_client):
    """django-lfs translates its management strings only with the context "manage", so the add-on's own catalog must
    carry every text of its own in the tab."""
    parent = make_product("Parent", sub_type=PRODUCT_WITH_VARIANTS)
    variant = make_product("Variant", sub_type=VARIANT, parent=parent)

    with translation.override("de"):
        content = admin_client.get(tab_url(variant)).content.decode()
        saved = save(admin_client, variant, [])
        message = admin_client.get(saved["Location"]).content.decode()

    for text in (
        "Ist Muster",
        "Dieses Produkt wird anderen Produkten als Muster angeboten.",
        "Muster aktiv",
        "Die Variante hat eigene Muster statt der ihres Elternprodukts.",
        "Muster sind Produkte, die zu diesem Produkt als Muster angeboten werden.",
    ):
        assert text in content
    assert "Muster wurden gespeichert." in message


@pytest.mark.parametrize(
    "path",
    [
        "samples-tab/{id}",
        "samples/{id}",
        "samples-inline/{id}",
        "add-samples/{id}",
        "remove-samples/{id}",
        "update-samples-state/{id}",
        "update-is-samples/{id}",
    ],
)
def test_the_urls_of_the_legacy_samples_page_are_gone(admin_client, path):
    """The legacy page no longer rendered; the tab under /manage/ replaces it and its update views."""
    product = make_product()

    assert admin_client.get("/samples/" + path.format(id=product.pk)).status_code == 404
    assert admin_client.post("/samples/" + path.format(id=product.pk)).status_code == 404
