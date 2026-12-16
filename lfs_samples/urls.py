"""URLs of the add-on: none any more. The samples tab is served by django-lfs under ``manage/product/<id>/tabs/samples/``,
and the legacy samples page with its URLs is gone. The module stays so that a project that still includes it starts;
remove the include from the project's URLs."""

urlpatterns: list = []
