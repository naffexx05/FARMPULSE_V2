from decimal import Decimal
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from farms.models import Crop, Farm


class SatelliteParcel(models.Model):
    """
    Cadastral field polygon mapped to Sentinel-2 multi-spectral Earth Observation bands.
    """
    STRESS_CHOICES = [
        ('optimal', 'Optimal Canopy Vigor (NDVI > 0.60)'),
        ('moderate_stress', 'Moderate Chlorophyll / Moisture Stress (NDVI 0.35–0.60)'),
        ('severe_stress', 'Severe Drought / Lodging Anomaly (NDVI < 0.35)'),
    ]

    farm = models.ForeignKey(Farm, on_delete=models.CASCADE, related_name='satellite_parcels')
    name = models.CharField(max_length=120, default="Primary Cropping Parcel")
    crop = models.ForeignKey(Crop, on_delete=models.SET_NULL, null=True, blank=True)
    polygon_geojson = models.JSONField(help_text="GeoJSON Polygon coordinates [[lng, lat], ...]")
    centroid_lat = models.DecimalField(max_digits=9, decimal_places=6, default=Decimal('-13.962612'))
    centroid_lng = models.DecimalField(max_digits=9, decimal_places=6, default=Decimal('33.774119'))
    calculated_area_ha = models.DecimalField(
        max_digits=7, decimal_places=2, default=Decimal('2.50'),
        validators=[MinValueValidator(Decimal('0.01'))],
    )

    # Earth Observation Telemetry (latest snapshot)
    mean_ndvi = models.DecimalField(
        max_digits=4, decimal_places=2, default=Decimal('0.64'),
        validators=[MinValueValidator(Decimal('-1.00')), MaxValueValidator(Decimal('1.00'))],
        help_text="Normalized Difference Vegetation Index (-1.0 to 1.0)",
    )
    soil_moisture_pct = models.DecimalField(
        max_digits=4, decimal_places=1, default=Decimal('27.5'),
        validators=[MinValueValidator(Decimal('0.0')), MaxValueValidator(Decimal('100.0'))],
        help_text="Volumetric 0-5cm topsoil moisture percentage",
    )
    stress_level = models.CharField(max_length=30, choices=STRESS_CHOICES, default='optimal')
    last_satellite_pass = models.DateField(auto_now=True)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return f"{self.name} ({self.calculated_area_ha} ha) — NDVI {self.mean_ndvi}"


class SatelliteObservation(models.Model):
    """
    Time-series Sentinel-2 pass observation for a parcel so seasonal NDVI
    and soil moisture trends can be tracked without overwriting history.
    """
    parcel = models.ForeignKey(SatelliteParcel, on_delete=models.CASCADE, related_name='observations')
    observed_date = models.DateField(db_index=True)
    mean_ndvi = models.DecimalField(
        max_digits=4, decimal_places=2,
        validators=[MinValueValidator(Decimal('-1.00')), MaxValueValidator(Decimal('1.00'))],
    )
    soil_moisture_pct = models.DecimalField(
        max_digits=4, decimal_places=1, null=True, blank=True,
        validators=[MinValueValidator(Decimal('0.0')), MaxValueValidator(Decimal('100.0'))],
    )
    cloud_cover_pct = models.PositiveSmallIntegerField(
        default=0, validators=[MaxValueValidator(100)],
    )
    notes = models.CharField(max_length=200, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-observed_date']
        unique_together = ('parcel', 'observed_date')

    def __str__(self):
        return f"{self.parcel.name} @ {self.observed_date}: NDVI {self.mean_ndvi}"


class ParametricInsurancePolicy(models.Model):
    """
    Zero-adjuster, satellite & weather-station rainfall-triggered smart micro-insurance policy.
    """
    STATUS_CHOICES = [
        ('active', 'Active Coverage'),
        ('triggered', 'Drought Triggered — Payout Dispatched'),
        ('matured', 'Matured (Normal Rainfall)'),
    ]
    MOBILE_MONEY_CHOICES = [
        ('Airtel Money', 'Airtel Money'),
        ('TNM Mpamba', 'TNM Mpamba'),
    ]

    farm = models.ForeignKey(Farm, on_delete=models.CASCADE, related_name='insurance_policies')
    station = models.ForeignKey(
        'climate.WeatherStation',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='insurance_policies',
        help_text="Reference DCCMS/Open-Meteo station governing the drought trigger.",
    )
    policy_number = models.CharField(max_length=40, unique=True)
    crop = models.ForeignKey(Crop, on_delete=models.PROTECT)
    coverage_ha = models.DecimalField(
        max_digits=7, decimal_places=2, default=Decimal('2.00'),
        validators=[MinValueValidator(Decimal('0.01'))],
    )
    sum_insured_mwk = models.DecimalField(
        max_digits=12, decimal_places=2, default=Decimal('400000.00'),
        validators=[MinValueValidator(Decimal('0.00'))],
    )
    premium_mwk = models.DecimalField(
        max_digits=10, decimal_places=2, default=Decimal('28000.00'),
        validators=[MinValueValidator(Decimal('0.00'))],
    )

    # Parametric Trigger Definition
    trigger_dry_spell_days = models.PositiveSmallIntegerField(
        default=14,
        validators=[MinValueValidator(1)],
        help_text="Consecutive dry days (< 1.5mm rain) required to trigger auto-payout",
    )
    trigger_window_start = models.DateField()
    trigger_window_end = models.DateField()

    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='active')
    observed_dry_spell_days = models.PositiveSmallIntegerField(default=0)
    payout_mwk = models.DecimalField(
        max_digits=12, decimal_places=2, default=Decimal('0.00'),
        validators=[MinValueValidator(Decimal('0.00'))],
    )
    mobile_money_provider = models.CharField(
        max_length=40, choices=MOBILE_MONEY_CHOICES, default="Airtel Money",
    )
    payout_recipient_phone = models.CharField(max_length=30, blank=True, default="")
    transaction_ref = models.CharField(max_length=80, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Parametric Insurance Policy"
        verbose_name_plural = "Parametric Insurance Policies"
        ordering = ['-created_at']

    def __str__(self):
        return f"Policy {self.policy_number} — {self.crop.name} ({self.get_status_display()})"

    def clean(self):
        from django.core.exceptions import ValidationError
        errors = {}
        if self.trigger_window_start and self.trigger_window_end and self.trigger_window_end < self.trigger_window_start:
            errors['trigger_window_end'] = 'Trigger window end must be on or after start date.'
        if self.farm_id and self.coverage_ha is not None and self.farm.total_land_ha is not None:
            if self.coverage_ha > self.farm.total_land_ha:
                errors['coverage_ha'] = f'Coverage ({self.coverage_ha} ha) cannot exceed farm total land ({self.farm.total_land_ha} ha).'
        if errors:
            raise ValidationError(errors)


class MlimiMessage(models.Model):
    """
    Persisted conversation turn for Mlimi AI, scoped per user & farm workspace
    so farmers keep their advisory thread across reloads and sessions.
    """
    ROLE_CHOICES = [
        ('user', 'Farmer'),
        ('assistant', 'Mlimi AI'),
    ]
    LANG_CHOICES = [
        ('en', 'English'),
        ('ch', 'Chichewa'),
        ('tum', 'Tumbuka'),
    ]
    ENGINE_CHOICES = [
        ('verified_engine', 'Verified Agronomic Engine'),
        ('gemini_hybrid', 'Gemini Hybrid AI'),
    ]

    user = models.ForeignKey(
        'auth.User', on_delete=models.CASCADE, related_name='mlimi_messages',
    )
    farm = models.ForeignKey(
        Farm, on_delete=models.CASCADE, null=True, blank=True, related_name='mlimi_messages',
    )
    role = models.CharField(max_length=12, choices=ROLE_CHOICES)
    lang = models.CharField(max_length=6, choices=LANG_CHOICES, default='ch')
    category = models.CharField(max_length=40, blank=True)
    content = models.TextField()
    audio_text = models.TextField(blank=True)
    context_used = models.JSONField(default=list, blank=True)
    suggested_followups = models.JSONField(default=list, blank=True)
    engine_mode = models.CharField(max_length=24, choices=ENGINE_CHOICES, default='verified_engine')
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ['created_at', 'id']
        indexes = [
            models.Index(fields=['user', 'farm', 'created_at'], name='mlimi_user_farm_dt_idx'),
        ]

    def __str__(self):
        return f"[{self.role}/{self.lang}] {self.user.username}: {self.content[:40]}"
