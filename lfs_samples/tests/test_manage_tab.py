"""The add-on registers its "Samples" tab on the product management page; django-lfs serves it under /manage/, so
the shop does not include the add-on's URLs for it, and its forms, filters and page links go to that URL."""

import pytest
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.urls import reverse

from lfs.catalog.models import Product
from lfs_samples.models import IsSample, ProductSamplesRelation


@pytest.fixture
def admin_client(client, db):
    call_command("lfs_init")
    client.force_login(get_user_model().objects.create_superuser("admin", "admin@example.com", "x"))
    return client


def make_product(name: str = "Board") -> Product:
    return Product.objects.create(name=name, slug=name.lower().replace(" ", "-"), sku=name, price=10, active=True)


def make_sample(name: str) -> Product:
    sample = make_product(name)
    IsSample.objects.create(product=sample)
    return sample


def test_samples_tab_is_listed_and_served_under_manage(admin_client):
    product = make_product()
    samples_url = f"/manage/product/{product.pk}/tabs/samples/"

    data_page = admin_client.get(reverse("lfs_manage_product_data", args=[product.pk])).content.decode()
    samples_page = admin_client.get(samples_url).content.decode()

    assert f'href="{samples_url}"' in data_page
    assert 'id="samples-content"' in samples_page
    assert f'hx-post="{samples_url}"' in samples_page
    assert f'hx-get="{samples_url}"' in samples_page


def test_the_old_route_of_the_tab_is_gone(admin_client):
    product = make_product()

    assert admin_client.get(f"/samples/product/{product.pk}/samples/").status_code == 404


def test_page_links_of_the_selectable_samples_go_to_the_tab(admin_client):
    product = make_product()
    for number in range(11):
        make_sample(f"Sample {number:02}")

    content = admin_client.get(f"/manage/product/{product.pk}/tabs/samples/", {"amount": 10}).content.decode()

    assert f'href="/manage/product/{product.pk}/tabs/samples/?amount=10&page=2"' in content


def test_adding_a_sample_through_the_tab(admin_client):
    product = make_product()
    sample = make_sample("Sample")

    admin_client.post(f"/manage/product/{product.pk}/tabs/samples/", {"action": "add", f"product-{sample.pk}": "on"})

    assert list(ProductSamplesRelation.objects.values_list("product", "sample")) == [(product.pk, sample.pk)]


def test_a_user_without_the_right_to_manage_the_shop_cannot_add_samples(client, db):
    call_command("lfs_init")
    product = make_product()
    sample = make_sample("Sample")
    client.force_login(get_user_model().objects.create_user("customer", "customer@example.com", "x"))

    response = client.post(f"/manage/product/{product.pk}/tabs/samples/", {"action": "add", f"product-{sample.pk}": "on"})

    assert response.status_code == 403
    assert not ProductSamplesRelation.objects.exists()
