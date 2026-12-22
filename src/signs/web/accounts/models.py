"""People who sign in through FlipFix."""

from typing import ClassVar

from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.db import models


class UserManager(BaseUserManager["User"]):
    pass


class User(AbstractBaseUser):
    """Someone FlipFix has signed in.

    FlipFix owns who people are and what they may do, so this keeps only what Signs
    shows and records: who they are at FlipFix, refreshed every time they sign in.
    Nobody signs in with a password here.
    """

    flipfix_sub = models.CharField(
        max_length=255, unique=True, help_text="FlipFix's id for this person, which never changes"
    )
    username = models.CharField(max_length=150, help_text="FlipFix username at last sign-in")
    name = models.CharField(max_length=255, blank=True)
    email = models.EmailField(blank=True)

    USERNAME_FIELD = "flipfix_sub"
    REQUIRED_FIELDS: ClassVar[list[str]] = []

    objects: ClassVar[UserManager] = UserManager()

    def __str__(self) -> str:
        return self.display_name

    @property
    def display_name(self) -> str:
        return self.name or self.username or self.flipfix_sub
