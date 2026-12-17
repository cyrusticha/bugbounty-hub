from django.contrib.auth import get_user_model

PASSWORD = "correct-horse-battery-staple"


def make_user(email="alice@example.com", display_name="Alice", password=PASSWORD, **extra):
    return get_user_model().objects.create_user(
        email=email, password=password, display_name=display_name, **extra
    )
