"""A short route to Wagtail's full draft, preview and publication workflow."""
from django.core.exceptions import PermissionDenied
from django.shortcuts import render
from django.urls import reverse
from django.views.decorators.http import require_safe
from wagtail.admin.menu import MenuItem

from .models import NewsletterPage, ThoughtIndexPage, ThoughtPage


def parent_for(user):
    if not user.has_perm("wagtailadmin.access_admin"):
        return None
    parent = ThoughtIndexPage.objects.first()
    if parent and (parent.permissions_for_user(user).can_add_subpage()
                   or parent.permissions_for_user(user).can_edit()):
        return parent


class ReadingMenu(MenuItem):
    def is_shown(self, request):
        return bool(parent_for(request.user))


@require_safe
def desk(request):
    parent = parent_for(request.user)
    if not parent:
        raise PermissionDenied
    rows = []
    for model in (NewsletterPage, ThoughtPage):
        for post in model.objects.child_of(parent).defer("body"):
            if post.permissions_for_user(request.user).can_edit():
                rows.append(post)
    rows.sort(key=lambda post: (post.date, post.pk), reverse=True)
    public = set(parent.get_children().live().public().values_list("pk", flat=True))
    return render(request, "church/reading_desk.html", {
        "parent": parent, "posts": rows, "public": public,
        "can_add": parent.permissions_for_user(request.user).can_add_subpage(),
        "next": reverse("reading_desk"),
    })
