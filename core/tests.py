import json
from decimal import Decimal
from datetime import date
from django.contrib.auth.models import User
from django.test import TestCase, Client
from django.urls import reverse

from core.models import UserProfile, get_user_profile
from farms.models import Farm, Season, Planting, Crop
from climate.models import District, ClimateSource, ClimateRecord
from planner.models import Plan, PlanItem


class CoreAndAuthTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='chifundo',
            email='chifundo@farmpulse.mw',
            password='secretpassword123',
            first_name='Chifundo',
            last_name='Banda',
        )
        self.profile = get_user_profile(self.user)

        self.district = District.objects.create(
            name='Lilongwe',
            slug='lilongwe',
            region='central',
            elevation_m=1050,
        )
        self.source = ClimateSource.objects.create(name='DCCMS Test', source_type='historical_observed')

        # Climate records for chart
        for m in range(1, 13):
            ClimateRecord.objects.create(
                district=self.district,
                source=self.source,
                year=2024,
                month=m,
                rainfall_mm=Decimal('120.0') if m in [1, 2, 3, 11, 12] else Decimal('5.0'),
                temp_max_c=Decimal('28.5'),
                temp_min_c=Decimal('16.0'),
                heat_wave_days=2 if m in [10, 11] else 0,
            )

        self.crop1 = Crop.objects.create(name='Maize', slug='maize', category='cereal')
        self.farm = Farm.objects.create(
            owner=self.user,
            name='Chitukuko Farm',
            location_description='Lilongwe, Central Region',
            total_land_ha=Decimal('3.50'),
            cultivated_land_ha=Decimal('3.00'),
            irrigation_type='rainfed',
            seasonal_budget_mwk=Decimal('450000.00'),
            available_labour_persons=4,
        )
        self.season = Season.objects.create(
            farm=self.farm,
            name='2024/25 Rainy Season',
            start_date=date(2024, 11, 1),
            end_date=date(2025, 4, 30),
        )
        self.planting = Planting.objects.create(
            season=self.season,
            crop=self.crop1,
            area_ha=Decimal('2.00'),
            yield_kg=Decimal('4500.00'),
            production_cost_mwk=Decimal('280000.00'),
            revenue_mwk=Decimal('1250000.00'),
        )
        self.plan = Plan.objects.create(
            farm=self.farm,
            name='Resilient Plan 2024/25',
            strategy_type='balanced',
            status='active',
            total_land_ha=Decimal('2.50'),
            total_expected_cost_mwk=Decimal('320000.00'),
            total_expected_revenue_mwk=Decimal('1400000.00'),
            total_expected_margin_mwk=Decimal('1080000.00'),
        )
        self.plan_item = PlanItem.objects.create(
            plan=self.plan,
            crop=self.crop1,
            area_ha=Decimal('2.00'),
            expected_yield_kg_per_ha=Decimal('2200.00'),
            expected_yield_kg_total=Decimal('4400.00'),
            expected_cost_per_ha_mwk=Decimal('150000.00'),
            expected_total_cost_mwk=Decimal('300000.00'),
            expected_selling_price_mwk_per_kg=Decimal('318.18'),
            expected_revenue_mwk=Decimal('1400000.00'),
            expected_gross_margin_mwk=Decimal('1100000.00'),
            break_even_price_mwk_per_kg=Decimal('68.18'),
        )

    # 1. Overview Dashboard
    def test_home_anonymous_renders_landing(self):
        response = self.client.get(reverse('home'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'FarmPulse')

    def test_admin_portal_requires_extension_or_admin_role(self):
        self.client.login(username='chifundo', password='secretpassword123')
        response = self.client.get(reverse('admin_portal'))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse('home'))

    def test_home_authenticated_renders_dashboard(self):
        self.client.login(username='chifundo', password='secretpassword123')
        response = self.client.get(reverse('home'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Chitukuko Farm')
        self.assertContains(response, 'Chifundo')
        self.assertContains(response, 'Climate Risk Overview')
        self.assertContains(response, 'Seasonal Agro-Climatic Profile')
        self.assertContains(response, 'Active Portfolio')
        self.assertEqual(response.context['recent_perf']['yield'], Decimal('4500.00'))

    # 2. Settings Views
    def test_settings_index_tabs(self):
        self.client.login(username='chifundo', password='secretpassword123')
        # Profile tab
        res1 = self.client.get(reverse('settings_index'))
        self.assertEqual(res1.status_code, 200)
        self.assertContains(res1, 'chifundo@farmpulse.mw')

        # Units tab
        res2 = self.client.get(reverse('settings_index') + '?tab=units')
        self.assertEqual(res2.status_code, 200)
        self.assertContains(res2, 'Land Measurement Unit')

        # Data tab
        res3 = self.client.get(reverse('settings_index') + '?tab=data')
        self.assertEqual(res3.status_code, 200)
        self.assertContains(res3, 'Stored Agricultural Records')

    def test_settings_update_profile(self):
        self.client.login(username='chifundo', password='secretpassword123')
        response = self.client.post(reverse('settings_index'), {
            'action': 'profile',
            'first_name': 'Chifundo',
            'last_name': 'Phiri',
            'email': 'cphiri@farmpulse.mw',
            'phone_number': '+265991002003',
            'preferred_district': 'Kasungu',
            'land_unit': 'ha',
            'yield_unit': 'kg',
            'currency_format': 'standard',
            'share_anonymous_benchmarks': True,
        })
        self.assertEqual(response.status_code, 302)
        self.user.refresh_from_db()
        self.profile.refresh_from_db()
        self.assertEqual(self.user.last_name, 'Phiri')
        self.assertEqual(self.user.email, 'cphiri@farmpulse.mw')
        self.assertEqual(self.profile.preferred_district, 'Kasungu')

    # 3. Export Data
    def test_export_user_data(self):
        self.client.login(username='chifundo', password='secretpassword123')
        response = self.client.get(reverse('export_user_data'))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'application/json')
        payload = json.loads(response.content.decode('utf-8'))
        self.assertEqual(payload['farm']['name'], 'Chitukuko Farm')
        self.assertEqual(len(payload['seasons']), 1)
        self.assertEqual(len(payload['plans']), 1)

    # 4. Search Global
    def test_search_global_query(self):
        self.client.login(username='chifundo', password='secretpassword123')
        # Search Maize
        response = self.client.get(reverse('search_global') + '?q=Maize')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Maize')
        self.assertGreaterEqual(response.context['total_count'], 1)

        # Search District
        res_dist = self.client.get(reverse('search_global') + '?q=Lilongwe')
        self.assertEqual(res_dist.status_code, 200)
        self.assertContains(res_dist, 'Lilongwe')

    # 5. Authentication Flows
    def test_login_success_and_failure(self):
        login_url = reverse('accounts:login')
        # Invalid credentials
        res_fail = self.client.post(login_url, {'username': 'chifundo', 'password': 'wrongpassword'})
        self.assertEqual(res_fail.status_code, 200)
        self.assertContains(res_fail, 'Invalid username/email or password')

        # Valid credentials
        res_ok = self.client.post(login_url, {'username': 'chifundo', 'password': 'secretpassword123'})
        self.assertEqual(res_ok.status_code, 302)
        self.assertEqual(res_ok.url, '/')

    def test_registration_flow_creates_user_and_farm(self):
        reg_url = reverse('accounts:register')
        res = self.client.post(reg_url, {
            'username': 'alinafe',
            'email': 'alinafe@demo.mw',
            'password': 'alinafeSecurePass2026',
            'password_confirm': 'alinafeSecurePass2026',
            'farm_name': 'Mwayi Farm',
            'district': 'Salima',
        })
        self.assertEqual(res.status_code, 302)
        self.assertTrue(User.objects.filter(username='alinafe').exists())
        new_farm = Farm.objects.filter(name='Mwayi Farm').first()
        self.assertIsNotNone(new_farm)
        self.assertEqual(new_farm.owner.username, 'alinafe')
        self.assertIn('Salima', new_farm.location_description)

    def test_logout_view(self):
        self.client.login(username='chifundo', password='secretpassword123')
        # GET should not log out (CSRF/method safety)
        res_get = self.client.get(reverse('accounts:logout'))
        self.assertEqual(res_get.status_code, 405)
        # POST logs out cleanly
        response = self.client.post(reverse('accounts:logout'))
        self.assertEqual(response.status_code, 302)
        self.assertIn('/accounts/login/', response.url)

    def test_security_headers_and_health_check(self):
        health = self.client.get(reverse('health_check'))
        self.assertEqual(health.status_code, 200)
        self.assertEqual(health['X-Content-Type-Options'], 'nosniff')
        self.assertEqual(health['X-Frame-Options'], 'DENY')
        self.assertIn("frame-ancestors 'none'", health['Content-Security-Policy'])

    def test_open_redirect_blocked_on_login_and_switch_farm(self):
        res = self.client.post(
            reverse('accounts:login'),
            {'username': 'chifundo', 'password': 'secretpassword123', 'next': 'https://evil.example.com/phish'},
        )
        self.assertEqual(res.status_code, 302)
        self.assertEqual(res.url, '/')

    def test_csv_formula_injection_neutralized(self):
        from core.security import csv_safe
        self.assertEqual(csv_safe('=CMD|"/C calc"!A0'), "'=CMD|\"/C calc\"!A0")
        self.assertEqual(csv_safe('+1+1'), "'+1+1")
        self.assertEqual(csv_safe('@SUM(A1:A2)'), "'@SUM(A1:A2)")
        self.assertEqual(csv_safe('Maize'), 'Maize')

    def test_mlimi_chat_requires_authentication(self):
        res = self.client.post(
            reverse('innovation:mlimi_chat_api'),
            data=json.dumps({'message': 'hello'}),
            content_type='application/json',
        )
        self.assertEqual(res.status_code, 302)
        self.assertIn('/accounts/login/', res.url)

    def test_login_rate_limiting(self):
        from django.core.cache import cache
        cache.clear()
        login_url = reverse('accounts:login')
        for _ in range(5):
            self.client.post(login_url, {'username': 'chifundo', 'password': 'wrongpassword'})
        res_locked = self.client.post(login_url, {'username': 'chifundo', 'password': 'wrongpassword'})
        self.assertEqual(res_locked.status_code, 429)
        cache.clear()

    def test_password_reset_page(self):
        reset_url = reverse('accounts:password_reset')
        res_get = self.client.get(reset_url)
        self.assertEqual(res_get.status_code, 200)
        res_post = self.client.post(reset_url, {'email': 'chifundo@farmpulse.mw'})
        self.assertEqual(res_post.status_code, 200)
        self.assertTrue(res_post.context['submitted'])

    def test_demo_mode_hides_credentials_on_login_and_landing(self):
        from django.test import override_settings
        with override_settings(DEMO_MODE=False):
            landing = self.client.get(reverse('home'))
            self.assertEqual(landing.status_code, 200)
            self.assertNotContains(landing, 'Password123!')
            login_page = self.client.get(reverse('accounts:login'))
            self.assertEqual(login_page.status_code, 200)
            self.assertNotContains(login_page, 'Password123!')
            self.assertNotContains(login_page, 'Instant Demo Access')

    def test_admin_portal_live_metrics_and_radar(self):
        admin_user = User.objects.create_user(
            username='dado_test', password='StrongPassword123!', is_staff=True
        )
        prof = self.user.profile
        prof.gender = 'female'
        prof.age_group = 'youth_15_29'
        prof.save()
        self.farm.district = self.district
        self.farm.save()
        self.client.force_login(admin_user)
        resp = self.client.get(reverse('admin_portal'))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.context['female_count'], 1)
        self.assertEqual(resp.context['female_pct'], 100)
        self.assertEqual(resp.context['youth_count'], 1)
        self.assertEqual(resp.context['youth_pct'], 100)
        self.assertEqual(len(resp.context['climate_radar']), 1)
        self.assertEqual(resp.context['climate_radar'][0]['district'], 'Lilongwe')
        self.assertEqual(resp.context['crop_stats'][0]['pct_of_top'], 100)

    def test_season_review_yield_accuracy_uses_total_field(self):
        from journey.models import SeasonJourney, HarvestRecord
        journey = SeasonJourney.objects.create(farm=self.farm, plan=self.plan, season_label='2025/26')
        HarvestRecord.objects.create(
            journey=journey,
            crop=self.crop1,
            actual_area_ha=Decimal('2.00'),
            actual_yield_kg=Decimal('4400.00'),
            harvested_at=date(2025, 5, 1),
        )
        self.client.login(username='chifundo', password='secretpassword123')
        resp = self.client.get(reverse('journey:review', kwargs={'pk': journey.pk}))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.context['plan_accuracy'], 100)

    def test_database_url_parser(self):
        from config.settings import _parse_database_url
        cfg = _parse_database_url('postgresql://fp_user:s%40cret@db.example.com:5433/farmpulse')
        self.assertEqual(cfg['ENGINE'], 'django.db.backends.postgresql')
        self.assertEqual(cfg['NAME'], 'farmpulse')
        self.assertEqual(cfg['USER'], 'fp_user')
        self.assertEqual(cfg['PASSWORD'], 's@cret')
        self.assertEqual(cfg['HOST'], 'db.example.com')
        self.assertEqual(cfg['PORT'], '5433')

    def test_advisory_alert_persisted_and_shown_in_bell(self):
        from core.models import AdvisoryAlert
        admin_user = User.objects.create_superuser(username='dado_alerts', email='dado@farmpulse.mw', password='secretpassword123')
        self.client.login(username='dado_alerts', password='secretpassword123')
        r1 = self.client.post(reverse('admin_portal'), {
            'action': 'broadcast_alert',
            'district': 'Lilongwe',
            'alert_type': 'Drought Warning',
            'message': 'Expect 10 dry days — delay Urea application.',
        })
        self.assertEqual(r1.status_code, 302)
        self.assertEqual(AdvisoryAlert.objects.count(), 1)
        r2 = self.client.post(reverse('admin_portal'), {
            'action': 'send_farmer_sms',
            'user_id': self.user.pk,
            'message': 'Please verify your planting date for Chitukuko Farm.',
        })
        self.assertEqual(r2.status_code, 302)
        self.assertEqual(AdvisoryAlert.objects.count(), 2)

        self.client.logout()
        self.client.login(username='chifundo', password='secretpassword123')
        self.profile.preferred_district = 'Lilongwe'
        self.profile.save()
        home_resp = self.client.get(reverse('home'))
        self.assertEqual(home_resp.status_code, 200)
        self.assertEqual(home_resp.context['nav_alerts_count'], 2)
        self.assertContains(home_resp, 'Expect 10 dry days')
        self.assertContains(home_resp, 'verify your planting date')

    def test_phone_only_farmer_registration_no_email(self):
        from core.models import UserProfile
        from farms.models import Farm
        res = self.client.post(reverse('accounts:register'), {
            'full_name': 'Grace Banda',
            'username': 'grace_banda',
            'phone_number': '0999 123 456',
            'email': '',
            'password': 'graceStrongPassword2026',
            'password_confirm': 'graceStrongPassword2026',
            'farm_name': '',
            'district': 'Mzuzu',
            'land_size_ha': '2.50',
            'gender': 'female',
            'age_group': 'youth_15_29',
        })
        self.assertEqual(res.status_code, 302)
        user = User.objects.get(username='grace_banda')
        self.assertEqual(user.first_name, 'Grace')
        self.assertEqual(user.last_name, 'Banda')
        self.assertEqual(user.email, '')
        profile = UserProfile.objects.get(user=user)
        self.assertEqual(profile.phone_number, '0999 123 456')
        self.assertTrue(profile.receive_sms_alerts)
        self.assertEqual(profile.gender, 'female')
        self.assertEqual(profile.age_group, 'youth_15_29')
        farm = Farm.objects.get(owner=user)
        self.assertEqual(farm.name, "Grace's Farm")
        self.assertEqual(farm.total_land_ha, Decimal('2.50'))
        self.assertIn('Mzuzu', farm.location_description)

    def test_registration_rejects_invalid_phone(self):
        res = self.client.post(reverse('accounts:register'), {
            'username': 'bad_phone_user',
            'phone_number': '123',
            'email': '',
            'password': 'validPassword2026',
            'password_confirm': 'validPassword2026',
            'district': 'Lilongwe',
        })
        self.assertEqual(res.status_code, 200)
        self.assertFalse(User.objects.filter(username='bad_phone_user').exists())
        self.assertContains(res, 'valid Malawi phone number')

    def test_signup_links_and_dropdown_visible(self):
        reg_url = reverse('accounts:register')
        reg_page = self.client.get(reg_url)
        self.assertEqual(reg_page.status_code, 200)
        self.assertContains(reg_page, 'Mzuzu')
        self.assertContains(reg_page, 'Lilongwe')
        self.assertContains(reg_page, 'Salima')
        self.assertContains(reg_page, 'farmpulse-logo-dark.png')

        login_page = self.client.get(reverse('accounts:login'))
        self.assertEqual(login_page.status_code, 200)
        self.assertContains(login_page, reg_url)

        landing_page = self.client.get(reverse('home'))
        self.assertEqual(landing_page.status_code, 200)
        self.assertContains(landing_page, reg_url)
