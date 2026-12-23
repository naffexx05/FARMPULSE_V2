from decimal import Decimal
import sys
from django import forms
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.models import User
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from .models import UserProfile
from .security import (
    get_client_ip,
    is_rate_limited,
    record_rate_hit,
    reset_rate_limit,
    safe_redirect_url,
)
from climate.models import District
from farms.models import Crop, Farm


class LoginForm(forms.Form):
    username = forms.CharField(
        max_length=150,
        widget=forms.TextInput(attrs={'class': 'fp-input', 'placeholder': 'Username or email', 'autofocus': True}),
    )
    password = forms.CharField(
        widget=forms.PasswordInput(attrs={'class': 'fp-input', 'placeholder': 'Password'}),
    )


MALAWI_DISTRICTS = [
    'Balaka', 'Blantyre', 'Chikwawa', 'Chiradzulu', 'Chitipa', 'Dedza',
    'Dowa', 'Karonga', 'Kasungu', 'Likoma', 'Lilongwe', 'Machinga',
    'Mangochi', 'Mchinji', 'Mulanje', 'Mwanza', 'Mzimba', 'Mzuzu',
    'Neno', 'Nkhata Bay', 'Nkhotakota', 'Nsanje', 'Ntcheu', 'Ntchisi',
    'Phalombe', 'Rumphi', 'Salima', 'Thyolo', 'Zomba',
]


def _get_district_choices():
    names = set(MALAWI_DISTRICTS)
    try:
        names.update(District.objects.values_list('name', flat=True))
    except Exception:
        pass
    ordered = sorted(n for n in names if n)
    return [(n, n) for n in ordered]


class RegisterForm(forms.Form):
    full_name = forms.CharField(
        max_length=150,
        required=False,
        widget=forms.TextInput(attrs={'class': 'fp-input', 'placeholder': 'e.g. Grace Banda', 'autocomplete': 'name'}),
    )
    username = forms.CharField(
        max_length=150,
        widget=forms.TextInput(attrs={'class': 'fp-input', 'placeholder': 'e.g. grace_banda', 'autocomplete': 'username'}),
    )
    phone_number = forms.CharField(
        max_length=30,
        required=False,
        widget=forms.TextInput(attrs={'class': 'fp-input', 'placeholder': 'e.g. 0999 123 456', 'inputmode': 'tel', 'autocomplete': 'tel'}),
    )
    email = forms.EmailField(
        required=False,
        widget=forms.EmailInput(attrs={'class': 'fp-input', 'placeholder': 'Optional (e.g. grace@farmpulse.mw)', 'autocomplete': 'email'}),
    )
    password = forms.CharField(
        widget=forms.PasswordInput(attrs={'class': 'fp-input', 'placeholder': 'At least 10 characters', 'autocomplete': 'new-password'}),
    )
    password_confirm = forms.CharField(
        widget=forms.PasswordInput(attrs={'class': 'fp-input', 'placeholder': 'Repeat password', 'autocomplete': 'new-password'}),
    )
    farm_name = forms.CharField(
        max_length=120,
        required=False,
        widget=forms.TextInput(attrs={'class': 'fp-input', 'placeholder': 'e.g. Tikondane Farm'}),
    )
    district = forms.ChoiceField(
        choices=[],
        initial='Lilongwe',
        widget=forms.Select(attrs={'class': 'fp-input'}),
    )
    land_size_ha = forms.DecimalField(
        max_digits=7,
        decimal_places=2,
        min_value=Decimal('0.10'),
        max_value=Decimal('5000.00'),
        required=False,
        initial=Decimal('1.50'),
        widget=forms.NumberInput(attrs={'class': 'fp-input', 'step': '0.1', 'min': '0.1', 'placeholder': 'e.g. 1.5'}),
    )
    gender = forms.ChoiceField(
        required=False,
        choices=[('', 'Prefer not to say'), ('female', 'Female'), ('male', 'Male'), ('other', 'Other')],
        widget=forms.Select(attrs={'class': 'fp-input'}),
    )
    age_group = forms.ChoiceField(
        required=False,
        choices=[('', 'Select (Optional)'), ('youth_15_29', 'Youth (15–29)'), ('adult_30_plus', 'Adult (30+)')],
        widget=forms.Select(attrs={'class': 'fp-input'}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['district'].choices = _get_district_choices()

    def clean_phone_number(self):
        raw = (self.cleaned_data.get('phone_number') or '').strip()
        if not raw:
            return ''
        digits = ''.join(ch for ch in raw if ch.isdigit())
        if len(digits) < 9 or len(digits) > 15:
            raise ValidationError('Please enter a valid Malawi phone number (e.g. 0999 123 456 or +265 999 123 456).')
        return raw

    def clean(self):
        cleaned_data = super().clean()
        p1 = cleaned_data.get('password')
        p2 = cleaned_data.get('password_confirm')
        username = (cleaned_data.get('username') or '').strip()
        email = (cleaned_data.get('email') or '').strip()

        if p1 and p2 and p1 != p2:
            self.add_error('password_confirm', 'Passwords do not match.')

        if username and User.objects.filter(username__iexact=username).exists():
            self.add_error('username', 'This username is already taken.')

        if email and User.objects.filter(email__iexact=email).exists():
            self.add_error('email', 'An account with this email already exists.')

        if p1:
            try:
                validate_password(p1, user=User(username=username, email=email))
            except ValidationError as exc:
                self.add_error('password', exc)

        return cleaned_data


_DB_READY_CHECKED = False


def ensure_database_ready():
    """One-time demo safety net in local DEBUG/DEMO_MODE only (never runs in prod or tests)."""
    global _DB_READY_CHECKED
    if _DB_READY_CHECKED or not getattr(settings, 'DEMO_MODE', False) or 'test' in sys.argv:
        return
    try:
        if User.objects.exists():
            _DB_READY_CHECKED = True
            return

        from django.db import connection
        from django.core.management import call_command
        tables = connection.introspection.table_names()
        if 'auth_user' not in tables:
            call_command('migrate', interactive=False)

        import runpy
        if not User.objects.filter(username='naffe').exists():
            runpy.run_module('seed_naffe', run_name='__main__')
        if not User.objects.filter(username='miriam').exists():
            runpy.run_module('seed_miriam_chiphaka', run_name='__main__')
        if User.objects.filter(is_staff=False).count() < 10 or not User.objects.filter(username='admin').exists():
            runpy.run_module('seed_ten_farmers', run_name='__main__')
        _DB_READY_CHECKED = True
    except Exception as exc:
        print(f"[FarmPulse DB Auto-init Error]: {exc}")


def user_login(request):
    ensure_database_ready()
    if request.user.is_authenticated:
        return redirect('home')

    raw_next = request.POST.get('next') or request.GET.get('next', '')
    next_url = safe_redirect_url(request, raw_next, fallback='') if raw_next not in ('', 'home') else ''

    if request.method == 'POST':
        form = LoginForm(request.POST)
        if form.is_valid():
            uname = form.cleaned_data['username'].strip()
            pwd = form.cleaned_data['password']
            client_ip = get_client_ip(request)
            rl_id = f"{client_ip}:{uname.lower()}"

            if is_rate_limited('login_ip', client_ip, max_attempts=15, window_seconds=300) or is_rate_limited(
                'login', rl_id, max_attempts=5, window_seconds=300
            ):
                messages.error(request, "Too many failed sign-in attempts. Please wait 5 minutes and try again.")
                return render(request, 'registration/login.html', {
                    'form': form,
                    'next': next_url,
                    'demo_mode': getattr(settings, 'DEMO_MODE', False),
                }, status=429)

            # Support login by email or username
            user_obj = User.objects.filter(email__iexact=uname).first()
            username_to_auth = user_obj.username if user_obj else uname

            user = authenticate(request, username=username_to_auth, password=pwd)
            if user is not None:
                reset_rate_limit('login', rl_id)
                login(request, user)
                # Ensure clean session fixation protection & active farm reset on new login
                request.session.pop('active_farm_id', None)
                profile = getattr(user, 'profile', None)

                if next_url:
                    messages.success(request, f"Welcome back, {user.first_name or user.username}!")
                    return redirect(next_url)

                if user.is_staff or user.is_superuser or (profile and profile.role in ['admin', 'extension_officer']):
                    messages.success(
                        request,
                        f"Welcome to the Extension & Operations Portal, {user.get_full_name() or user.username}.",
                    )
                    return redirect('admin_portal')
                else:
                    messages.success(
                        request,
                        f"Welcome back, {user.first_name or user.username}! Ready for farm planning.",
                    )
                    return redirect('home')
            else:
                record_rate_hit('login', rl_id, window_seconds=300)
                record_rate_hit('login_ip', client_ip, window_seconds=300)
                messages.error(request, "Invalid username/email or password.")
    else:
        form = LoginForm()

    demo_mode = getattr(settings, 'DEMO_MODE', False)
    demo_farmer_username = 'naffe'
    demo_farmer_label = 'Farmer Demo'
    if demo_mode:
        demo_user = (
            User.objects.filter(username='naffe', is_active=True).first()
            or User.objects.filter(username='miriam', is_active=True).first()
        )
        if not demo_user or not demo_user.check_password('Password123!'):
            demo_user = next(
                (u for u in User.objects.filter(is_staff=False, is_active=True).order_by('id') if u.check_password('Password123!')),
                User.objects.filter(is_staff=False, is_active=True).order_by('id').first(),
            )
        if demo_user:
            demo_farmer_username = demo_user.username
            demo_farmer_label = f"{demo_user.get_full_name() or demo_user.username} · Farmer"

    return render(request, 'registration/login.html', {
        'form': form,
        'next': next_url,
        'demo_mode': demo_mode,
        'demo_farmer_username': demo_farmer_username,
        'demo_farmer_label': demo_farmer_label,
    })


def user_register(request):
    if request.user.is_authenticated:
        return redirect('home')

    if request.method == 'POST':
        client_ip = get_client_ip(request)
        if is_rate_limited('register', client_ip, max_attempts=5, window_seconds=600):
            messages.error(request, "Too many registration attempts. Please try again later.")
            return render(request, 'registration/register.html', {'form': RegisterForm()}, status=429)

        form = RegisterForm(request.POST)
        if form.is_valid():
            record_rate_hit('register', client_ip, window_seconds=600)
            full_name = (form.cleaned_data.get('full_name') or '').strip()
            name_parts = full_name.split(None, 1) if full_name else []
            first_name = name_parts[0][:150] if name_parts else ''
            last_name = name_parts[1][:150] if len(name_parts) > 1 else ''
            username = form.cleaned_data['username'].strip()
            phone_number = (form.cleaned_data.get('phone_number') or '').strip()[:30]
            email = (form.cleaned_data.get('email') or '').strip()
            password = form.cleaned_data['password']
            farm_name = (form.cleaned_data.get('farm_name') or '').strip() or f"{first_name or username}'s Farm"
            district_name = form.cleaned_data['district'].strip()
            land_ha = form.cleaned_data.get('land_size_ha') or Decimal('1.50')
            cultivated_ha = min(land_ha, round(land_ha * Decimal('0.80'), 2)) or land_ha
            gender = form.cleaned_data.get('gender') or ''
            age_group = form.cleaned_data.get('age_group') or ''

            dist_obj = District.objects.filter(name__icontains=district_name).first()

            # 1. Create User
            user = User.objects.create_user(
                username=username,
                email=email,
                password=password,
                first_name=first_name,
                last_name=last_name,
            )

            # 2. Create Profile (linked for USSD *384*77# & DADO alerts)
            UserProfile.objects.create(
                user=user,
                phone_number=phone_number,
                preferred_district=dist_obj.name if dist_obj else district_name,
                district=dist_obj,
                gender=gender,
                age_group=age_group,
                receive_sms_alerts=bool(phone_number),
            )

            # 3. Create initial Farm (valid soil_type choice)
            farm = Farm.objects.create(
                owner=user,
                name=farm_name[:120],
                district=dist_obj,
                location_description=f"{dist_obj.name if dist_obj else district_name}, Malawi",
                total_land_ha=land_ha,
                cultivated_land_ha=cultivated_ha,
                irrigation_type='rainfed',
                soil_type='loam',
            )
            maize = Crop.objects.filter(slug='maize').first()
            gnuts = Crop.objects.filter(slug='groundnuts').first()
            if maize:
                farm.preferred_crops.add(maize)
            if gnuts:
                farm.preferred_crops.add(gnuts)

            # 4. Authenticate & Log in
            login(request, user)
            request.session['active_farm_id'] = farm.pk
            messages.success(request, f"Account created! Welcome to FarmPulse, {first_name or username}.")
            return redirect('home')
    else:
        form = RegisterForm()

    return render(request, 'registration/register.html', {
        'form': form,
    })


@require_POST
def user_logout(request):
    logout(request)
    messages.info(request, "You have been logged out.")
    return redirect(reverse('accounts:login'))


def user_password_reset(request):
    """
    Password reset request endpoint with IP rate limiting and non-enumerating response.
    """
    submitted = False
    if request.method == 'POST':
        client_ip = get_client_ip(request)
        if is_rate_limited('pw_reset', client_ip, max_attempts=5, window_seconds=600):
            messages.error(request, "Too many reset requests. Please try again in 10 minutes.")
            return render(request, 'registration/password_reset.html', {'submitted': False}, status=429)
        email = request.POST.get('email', '').strip()
        if email:
            record_rate_hit('pw_reset', client_ip, window_seconds=600)
            messages.success(request, "If an account exists for that email, password reset instructions have been sent.")
            submitted = True

    return render(request, 'registration/password_reset.html', {
        'submitted': submitted,
    })
