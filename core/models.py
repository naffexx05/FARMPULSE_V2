from django.db import models
from django.contrib.auth.models import User


class UserProfile(models.Model):
    """
    User settings, display preferences, and regional units for FarmPulse.
    """
    LAND_UNIT_CHOICES = [
        ('ha', 'Hectares (ha)'),
        ('acre', 'Acres (ac)'),
    ]
    YIELD_UNIT_CHOICES = [
        ('kg', 'Kilograms (kg)'),
        ('bag_50kg', '50 kg Bags'),
    ]
    CURRENCY_FORMAT_CHOICES = [
        ('standard', 'MWK 1,250,000 (Standard)'),
        ('compact', 'MWK 1.25M (Compact)'),
    ]
    ROLE_CHOICES = [
        ('farmer', 'Smallholder Farmer'),
        ('extension_officer', 'District Extension Officer (DADO)'),
        ('admin', 'National Platform Administrator'),
    ]
    GENDER_CHOICES = [
        ('female', 'Female'),
        ('male', 'Male'),
        ('other', 'Other / Prefer not to say'),
    ]
    AGE_GROUP_CHOICES = [
        ('youth_15_29', 'Youth (15–29 years)'),
        ('adult_30_plus', 'Adult (30+ years)'),
    ]

    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='profile')
    role = models.CharField(max_length=30, choices=ROLE_CHOICES, default='farmer')
    gender = models.CharField(max_length=20, choices=GENDER_CHOICES, blank=True)
    age_group = models.CharField(max_length=20, choices=AGE_GROUP_CHOICES, blank=True)
    organization = models.CharField(max_length=120, blank=True, help_text="Cooperative, District Office, or Agribusiness")
    phone_number = models.CharField(max_length=30, blank=True)
    preferred_district = models.CharField(max_length=80, default="Lilongwe", blank=True)
    district = models.ForeignKey(
        'climate.District',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='user_profiles',
        help_text="Normalized link to the user's primary district.",
    )

    # Units & Display
    land_unit = models.CharField(max_length=10, choices=LAND_UNIT_CHOICES, default='ha')
    yield_unit = models.CharField(max_length=10, choices=YIELD_UNIT_CHOICES, default='kg')
    currency_format = models.CharField(max_length=20, choices=CURRENCY_FORMAT_CHOICES, default='standard')

    # Data & Privacy
    share_anonymous_benchmarks = models.BooleanField(
        default=True,
        help_text="Contribute anonymized yield observations to national agricultural indices."
    )
    receive_sms_alerts = models.BooleanField(
        default=False,
        help_text="Receive extreme weather and market price threshold notifications."
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"Profile: {self.user.username} ({self.get_role_display()})"

    @property
    def is_extension_or_admin(self):
        return self.role in ['extension_officer', 'admin'] or self.user.is_staff or self.user.is_superuser



class AdvisoryAlert(models.Model):
    """
    Persisted DADO/extension advisory alerts dispatched via SMS or in-app bell.
    When recipient is null, the alert is a broadcast for target_district (or 'All Districts').
    """
    CHANNEL_CHOICES = [
        ('sms', 'SMS Only'),
        ('in_app', 'In-App Only'),
        ('both', 'SMS & In-App'),
    ]

    recipient = models.ForeignKey(
        User, on_delete=models.CASCADE, null=True, blank=True, related_name='advisory_alerts',
        help_text="Null for district/national broadcasts.",
    )
    target_district = models.CharField(max_length=80, default='All Districts')
    alert_type = models.CharField(max_length=60, default='Weather Warning')
    channel = models.CharField(max_length=12, choices=CHANNEL_CHOICES, default='both')
    message = models.TextField()
    recipient_count = models.PositiveIntegerField(default=0)
    created_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name='sent_alerts',
    )
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        scope = self.recipient.username if self.recipient else self.target_district
        return f"[{self.alert_type}] {scope} ({self.created_at:%Y-%m-%d})"


def get_user_profile(user):
    """Safe helper to retrieve or create UserProfile."""
    profile, _ = UserProfile.objects.get_or_create(user=user)
    return profile
