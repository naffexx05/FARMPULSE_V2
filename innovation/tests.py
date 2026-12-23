from decimal import Decimal
from datetime import date, timedelta
from django.contrib.auth.models import User
from django.test import TestCase, Client
from django.urls import reverse

from core.models import get_user_profile
from farms.models import Farm, Crop
from climate.models import District, WeatherStation, DailyWeatherObservation, WeatherForecast, ClimateSource, ClimateRecord
from market.models import MarketHub, DailyMarketPrice, TransportCost
from planner.models import Plan, PlanItem, InputCostBenchmark, SeasonalInputCost
from planner.engine import get_crop_benchmarks, simulate_game_shocks
from journey.models import SeasonJourney
from innovation.models import SatelliteParcel, SatelliteObservation, ParametricInsurancePolicy
from innovation.mlimi_engine import MlimiAIEngine


class InnovationTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='innovator', password='password123')
        self.profile = get_user_profile(self.user)
        self.profile.phone_number = '+265991234567'
        self.profile.preferred_district = 'Lilongwe'
        self.district = District.objects.create(name='Lilongwe', slug='lilongwe', region='central', elevation_m=1050)
        self.profile.district = self.district
        self.profile.save()
        self.crop = Crop.objects.create(name='Maize', slug='maize', category='cereal', drought_tolerance='low')
        self.farm = Farm.objects.create(
            owner=self.user,
            name='Mzuzu Innovation Hub Farm',
            district=self.district,
            location_description='Lilongwe, Central Region',
            total_land_ha=Decimal('3.00'),
            cultivated_land_ha=Decimal('2.50'),
            soil_type='sandy_clay_loam',
            soil_ph=Decimal('4.9'),
        )
        self.parcel = SatelliteParcel.objects.create(
            farm=self.farm,
            name='Test Plot A',
            crop=self.crop,
            polygon_geojson=[[33.77, -13.96], [33.78, -13.96], [33.78, -13.97], [33.77, -13.97]],
            centroid_lat=Decimal('-13.965'),
            centroid_lng=Decimal('33.775'),
            calculated_area_ha=Decimal('2.20'),
            mean_ndvi=Decimal('0.71'),
            soil_moisture_pct=Decimal('31.5'),
        )
        self.policy = ParametricInsurancePolicy.objects.create(
            farm=self.farm,
            policy_number='FP-TEST-001',
            crop=self.crop,
            coverage_ha=Decimal('2.00'),
            sum_insured_mwk=Decimal('400000.00'),
            premium_mwk=Decimal('28000.00'),
            trigger_dry_spell_days=14,
            trigger_window_start=date(2024, 12, 15),
            trigger_window_end=date(2025, 1, 30),
            status='active',
            observed_dry_spell_days=6,
        )

    def test_satellite_twin_view(self):
        self.client.login(username='innovator', password='password123')
        response = self.client.get(reverse('innovation:satellite_twin'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Test Plot A')
        self.assertContains(response, 'NDVI')
        self.assertEqual(response.context['active_parcel'], self.parcel)

    def test_ussd_simulator_view(self):
        self.client.login(username='innovator', password='password123')
        response = self.client.get(reverse('innovation:ussd_simulator'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '*384*77#')

    def test_ussd_api_root_and_submenus(self):
        # Root menu
        r_root = self.client.get(reverse('innovation:ussd_api') + '?text=')
        self.assertEqual(r_root.status_code, 200)
        self.assertTrue(r_root.content.decode('utf-8').startswith('CON FarmPulse'))

        # Option 1: Commodity Prices
        r_prices = self.client.get(reverse('innovation:ussd_api') + '?text=1')
        self.assertEqual(r_prices.status_code, 200)
        self.assertIn('Chimanga', r_prices.content.decode('utf-8'))

        # Option 2: Weather alert
        r_weather = self.client.get(reverse('innovation:ussd_api') + '?text=2')
        self.assertEqual(r_weather.status_code, 200)
        self.assertIn('Lilongwe Weather Alert', r_weather.content.decode('utf-8'))

        # Option 4: Chichewa advisory
        r_adv = self.client.get(reverse('innovation:ussd_api') + '?text=4')
        self.assertEqual(r_adv.status_code, 200)
        self.assertIn('Uphungu wa Nthawi ya Mvula', r_adv.content.decode('utf-8'))

    def test_parametric_insurance_simulation_trigger(self):
        self.client.login(username='innovator', password='password123')
        # Simulate dry spell of 16 days (>= 14 days threshold)
        response = self.client.post(reverse('innovation:parametric_insurance'), {
            'dry_spell_days': 16,
        })
        self.assertEqual(response.status_code, 302)
        self.policy.refresh_from_db()
        self.assertEqual(self.policy.status, 'triggered')
        self.assertEqual(self.policy.payout_mwk, Decimal('400000.00'))
        self.assertTrue(self.policy.transaction_ref.startswith('TX-AIRTEL-MW-'))

    def test_mlimi_advisor_bilingual_view(self):
        self.client.login(username='innovator', password='password123')
        # Chichewa
        res_ch = self.client.get(reverse('innovation:mlimi_advisor') + '?lang=ch')
        self.assertEqual(res_ch.status_code, 200)
        self.assertContains(res_ch, 'Kusamalira Nthaka')

        # English
        res_en = self.client.get(reverse('innovation:mlimi_advisor') + '?lang=en')
        self.assertEqual(res_en.status_code, 200)
        self.assertContains(res_en, 'Soil Health')

    def test_mlimi_chat_api_chichewa_and_english(self):
        self.client.login(username='innovator', password='password123')

        # Test Chichewa planting query
        res_ch = self.client.post(
            reverse('innovation:mlimi_chat_api'),
            data={'message': 'Ndidzale liti chimanga ngati mvula yachedwa?', 'lang': 'ch'},
            content_type='application/json',
        )
        self.assertEqual(res_ch.status_code, 200)
        data_ch = res_ch.json()
        self.assertTrue(data_ch['success'])
        self.assertEqual(data_ch['category'], 'planting_dates')
        self.assertIn('Malangizo', data_ch['reply'])
        self.assertIn('SC 403', data_ch['reply'])
        self.assertTrue(len(data_ch['suggested_followups']) > 0)

        # Test English Break-Even query
        res_en = self.client.post(
            reverse('innovation:mlimi_chat_api'),
            data={'message': 'Is an offered price of MWK 750/kg profitable for my maize crop?', 'lang': 'en'},
            content_type='application/json',
        )
        self.assertEqual(res_en.status_code, 200)
        data_en = res_en.json()
        self.assertTrue(data_en['success'])
        self.assertEqual(data_en['category'], 'break_even_pricing')
        self.assertIn('Economic Verdict', data_en['reply'])
        self.assertIn('750', data_en['reply'])

    def test_ussd_api_personalized_by_phone_number(self):
        station = WeatherStation.objects.create(
            station_id='TST-LL-01', name='Chitedze Test', district=self.district,
            latitude=Decimal('-13.98'), longitude=Decimal('33.64'), is_active=True,
        )
        for i in range(10):
            WeatherForecast.objects.create(
                station=station,
                target_date=date(2025, 1, 1) + timedelta(days=i),
                expected_rain_mm=Decimal('0.0'),
                rain_probability_pct=10,
                temp_max_c=Decimal('31.0'),
                temp_min_c=Decimal('19.0'),
            )
        plan = Plan.objects.create(
            farm=self.farm, name='My Test Plan', total_land_ha=Decimal('2.00'),
            total_expected_cost_mwk=Decimal('200000.00'),
            total_expected_revenue_mwk=Decimal('600000.00'),
            total_expected_margin_mwk=Decimal('400000.00'),
        )
        PlanItem.objects.create(
            plan=plan, crop=self.crop, area_ha=Decimal('2.00'),
            expected_yield_kg_per_ha=Decimal('2000.00'), expected_yield_kg_total=Decimal('4000.00'),
            expected_cost_per_ha_mwk=Decimal('100000.00'), expected_total_cost_mwk=Decimal('200000.00'),
            expected_selling_price_mwk_per_kg=Decimal('150.00'), expected_revenue_mwk=Decimal('600000.00'),
            expected_gross_margin_mwk=Decimal('400000.00'), break_even_price_mwk_per_kg=Decimal('112.00'),
        )
        hub = MarketHub.objects.create(
            hub_id='HUB-LL-1', name='Mitundu Hub', district=self.district,
            latitude=Decimal('-14.12'), longitude=Decimal('33.80'),
        )
        DailyMarketPrice.objects.create(
            hub=hub, crop=self.crop, date=date(2025, 1, 5),
            price_farmgate_mwk=Decimal('320.00'), price_wholesale_mwk=Decimal('410.00'),
        )
        self.policy.station = station
        self.policy.save()

        # Root personalized greeting
        r0 = self.client.post(reverse('innovation:ussd_api'), {'text': '', 'phoneNumber': '0991234567'})
        self.assertIn('Mzuzu Innovation Hub Farm', r0.content.decode())
        # Menu 1 -> Maize live DailyMarketPrice
        r1 = self.client.post(reverse('innovation:ussd_api'), {'text': '1*1', 'phoneNumber': '+265991234567'})
        self.assertIn('Mitundu Hub', r1.content.decode())
        self.assertIn('410', r1.content.decode())
        # Menu 2 -> Station forecast dry-spell alert
        r2 = self.client.post(reverse('innovation:ussd_api'), {'text': '2', 'phoneNumber': '+265991234567'})
        self.assertIn('HIGH (10 dry days)', r2.content.decode())
        # Menu 3 -> Saved plan break-even
        r3 = self.client.post(reverse('innovation:ussd_api'), {'text': '3', 'phoneNumber': '+265991234567'})
        self.assertIn('MWK 112/kg', r3.content.decode())
        # Menu 5 -> Real policy number
        r5 = self.client.post(reverse('innovation:ussd_api'), {'text': '5', 'phoneNumber': '+265991234567'})
        self.assertIn('FP-TEST-001', r5.content.decode())

    def test_insurance_sync_from_station_observations(self):
        station = WeatherStation.objects.create(
            station_id='TST-INS-01', name='Dry Test Station', district=self.district,
            latitude=Decimal('-13.98'), longitude=Decimal('33.64'), is_active=True,
        )
        for i in range(15):
            DailyWeatherObservation.objects.create(
                station=station,
                date=date(2024, 12, 20) + timedelta(days=i),
                rainfall_mm=Decimal('0.2'),
            )
        self.policy.station = station
        self.policy.save()
        self.client.login(username='innovator', password='password123')
        resp = self.client.post(reverse('innovation:parametric_insurance'), {'action': 'sync_station'})
        self.assertEqual(resp.status_code, 302)
        self.policy.refresh_from_db()
        self.assertEqual(self.policy.observed_dry_spell_days, 15)
        self.assertEqual(self.policy.status, 'triggered')

    def test_satellite_twin_loads_observation_history(self):
        SatelliteObservation.objects.create(
            parcel=self.parcel, observed_date=date(2025, 1, 1),
            mean_ndvi=Decimal('0.52'), soil_moisture_pct=Decimal('24.0'),
        )
        SatelliteObservation.objects.create(
            parcel=self.parcel, observed_date=date(2025, 1, 11),
            mean_ndvi=Decimal('0.74'), soil_moisture_pct=Decimal('33.5'),
        )
        self.client.login(username='innovator', password='password123')
        resp = self.client.get(reverse('innovation:satellite_twin'))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(resp.context['observations']), 2)
        self.assertIn('0.74', resp.context['ndvi_history_values_json'])

    def test_mlimi_engine_uses_live_station_journey_and_arbitrage(self):
        other_dist = District.objects.create(name='Blantyre', slug='blantyre', region='southern', elevation_m=1030)
        hub_local = MarketHub.objects.create(
            hub_id='HUB-ML-L', name='Mitundu Local', district=self.district,
            latitude=Decimal('-14.12'), longitude=Decimal('33.80'),
        )
        hub_dest = MarketHub.objects.create(
            hub_id='HUB-ML-B', name='Limbe Terminal', district=other_dist,
            latitude=Decimal('-15.81'), longitude=Decimal('35.06'),
        )
        DailyMarketPrice.objects.create(
            hub=hub_local, crop=self.crop, date=date(2025, 1, 5),
            price_farmgate_mwk=Decimal('280.00'), price_wholesale_mwk=Decimal('310.00'),
        )
        DailyMarketPrice.objects.create(
            hub=hub_dest, crop=self.crop, date=date(2025, 1, 5),
            price_farmgate_mwk=Decimal('350.00'), price_wholesale_mwk=Decimal('420.00'),
        )
        TransportCost.objects.create(
            from_location='Mitundu', to_market='Limbe', cost_per_50kg_bag_mwk=Decimal('2000.00'),
        )
        SeasonJourney.objects.create(farm=self.farm, season_label='2025/26 Main', status='active')
        station = WeatherStation.objects.create(
            station_id='TST-AI-01', name='Chitedze AI', district=self.district,
            latitude=Decimal('-13.98'), longitude=Decimal('33.64'), is_active=True,
        )
        src = ClimateSource.objects.create(name='Test ERA5', source_type='historical_observed')
        for yr in (2022, 2023, 2024, 2025):
            ClimateRecord.objects.create(
                district=self.district, source=src, year=yr, month=1,
                rainfall_mm=Decimal('220.0'), dry_spell_days_max=13, temp_max_c=Decimal('29.0'),
            )
        engine = MlimiAIEngine(farm=self.farm, user=self.user)
        self.assertIsNotNone(engine.context['climate_outlook'])
        self.assertEqual(engine.context['active_journey']['season_label'], '2025/26 Main')
        self.assertEqual(engine.context['arbitrage']['dest_hub'], 'Limbe Terminal')
        self.assertEqual(engine.context['arbitrage']['net_gain'], 100.0)
        arb_res = engine.process_query('Where is the best market to sell maize?', force_lang='en')
        self.assertIn('Limbe Terminal', arb_res['reply'])

    def test_planner_engine_unified_pricing_ph_and_drought_tolerance(self):
        InputCostBenchmark.objects.create(
            crop=self.crop, input_category='seed', description='Hybrid',
            benchmark_price_mwk_per_ha=Decimal('80000.00'), season_year=2025,
        )
        InputCostBenchmark.objects.create(
            crop=self.crop, input_category='basal_fert', description='NPK',
            benchmark_price_mwk_per_ha=Decimal('180000.00'), season_year=2025,
        )
        SeasonalInputCost.objects.create(
            farm=self.farm, crop=self.crop, season_year=2025,
            seed_cost_mwk_per_ha=Decimal('100000.00'),
        )
        hub = MarketHub.objects.create(
            hub_id='HUB-PL-1', name='Mchesi Hub', district=self.district,
            latitude=Decimal('-13.97'), longitude=Decimal('33.79'),
        )
        DailyMarketPrice.objects.create(
            hub=hub, crop=self.crop, date=date(2025, 1, 5),
            price_farmgate_mwk=Decimal('455.00'),
        )
        bm = get_crop_benchmarks(self.crop, farm=self.farm, district_slug='lilongwe')
        self.assertEqual(bm['cost_ha_mwk'], Decimal('280000.00'))
        self.assertIn('Farmer Seasonal Ledger', bm['cost_source'])
        self.assertEqual(bm['price_kg_mwk'], Decimal('455.00'))
        self.assertIn('Mchesi Hub', bm['price_source'])
        self.assertIn('Soil pH 4.9 stress', bm['yield_source'])

        sorghum = Crop.objects.create(name='Sorghum', slug='sorghum', category='cereal', drought_tolerance='high')
        plan_stub = {
            'total_margin_mwk': 500000,
            'items': [
                {'crop': self.crop, 'area_ha': Decimal('1.0'), 'yield_kg_ha': Decimal('2000'), 'total_cost_mwk': Decimal('200000'), 'price_kg_mwk': Decimal('400'), 'gross_margin_mwk': Decimal('600000')},
                {'crop': sorghum, 'area_ha': Decimal('1.0'), 'yield_kg_ha': Decimal('2000'), 'total_cost_mwk': Decimal('200000'), 'price_kg_mwk': Decimal('400'), 'gross_margin_mwk': Decimal('600000')},
            ],
        }
        sim = simulate_game_shocks(plan_stub, rainfall_delta_pct=-30.0)
        maize_yield = next(i['sim_yield_total_kg'] for i in sim['sim_items'] if i['crop_slug'] == 'maize')
        sorghum_yield = next(i['sim_yield_total_kg'] for i in sim['sim_items'] if i['crop_slug'] == 'sorghum')
        self.assertGreater(sorghum_yield, maize_yield)

    def test_mlimi_v5_loss_verdict_crop_match_tumbuka_and_persistence(self):
        from innovation.models import MlimiMessage
        gnut = Crop.objects.create(name='Groundnuts', slug='groundnuts', category='legume')
        plan = Plan.objects.create(
            farm=self.farm, name='Test Multi-Crop Plan', total_land_ha=Decimal('2.00'),
            total_expected_cost_mwk=Decimal('400000.00'),
            total_expected_revenue_mwk=Decimal('900000.00'),
            total_expected_margin_mwk=Decimal('500000.00'),
        )
        PlanItem.objects.create(
            plan=plan, crop=self.crop, area_ha=Decimal('1.00'),
            expected_yield_kg_per_ha=Decimal('2000.00'), expected_yield_kg_total=Decimal('2000.00'),
            expected_cost_per_ha_mwk=Decimal('200000.00'), expected_total_cost_mwk=Decimal('200000.00'),
            expected_selling_price_mwk_per_kg=Decimal('400.00'), expected_revenue_mwk=Decimal('800000.00'),
            expected_gross_margin_mwk=Decimal('600000.00'), break_even_price_mwk_per_kg=Decimal('200.00'),
        )
        PlanItem.objects.create(
            plan=plan, crop=gnut, area_ha=Decimal('1.00'),
            expected_yield_kg_per_ha=Decimal('1000.00'), expected_yield_kg_total=Decimal('1000.00'),
            expected_cost_per_ha_mwk=Decimal('350000.00'), expected_total_cost_mwk=Decimal('350000.00'),
            expected_selling_price_mwk_per_kg=Decimal('900.00'), expected_revenue_mwk=Decimal('900000.00'),
            expected_gross_margin_mwk=Decimal('550000.00'), break_even_price_mwk_per_kg=Decimal('400.00'),
        )

        engine = MlimiAIEngine(farm=self.farm, user=self.user)
        # 1. Loss warning for bid below break-even (never claims profitable!)
        loss_res = engine.process_query('Is MWK 100/kg profitable for maize?', force_lang='en')
        self.assertEqual(loss_res['verdict'], 'loss')
        self.assertIn('LOSS WARNING', loss_res['reply'])
        self.assertNotIn('highly viable', loss_res['reply'])

        # 2. Crop-specific groundnuts check (300 < 400 BE => loss, even though 300 > 200 maize BE!)
        gnut_res = engine.process_query('Is an offer of MWK 300/kg profitable for groundnuts?', force_lang='en')
        self.assertEqual(gnut_res['verdict'], 'loss')
        self.assertIn('Groundnuts', gnut_res['reply'])

        # 3. Marginal check (215 is +7.5% over 200)
        marg_res = engine.process_query('Is MWK 215/kg profitable for maize?', force_lang='en')
        self.assertEqual(marg_res['verdict'], 'marginal')

        # 4. Fertilizer includes live Soil pH 4.9 alert
        fert_res = engine.process_query('What fertilizer schedule should I use?', force_lang='en')
        self.assertIn('4.9', fert_res['reply'])
        self.assertIn('Acidic', fert_res['reply'])

        # 5. Live insurance & satellite handlers pull real DB values
        ins_res = engine.process_query('What is my insurance status?', force_lang='en')
        self.assertIn('FP-TEST-001', ins_res['reply'])
        sat_res = engine.process_query('What is my satellite NDVI?', force_lang='en')
        self.assertIn('Test Plot A', sat_res['reply'])
        self.assertIn('0.71', sat_res['reply'])

        # 6. Tumbuka auto-detection + view rendering
        tum_res = engine.process_query('Kasi ningapanda pawuli ngoma?')
        self.assertEqual(tum_res['lang'], 'tum')
        self.assertIn('Ulongozgi', tum_res['reply'])

        # 7. Persisted chat history + clear endpoint
        self.client.login(username='innovator', password='password123')
        chat_resp = self.client.post(
            reverse('innovation:mlimi_chat_api'),
            data={'message': 'Should I store maize in PICS bags?'},
            content_type='application/json',
        )
        self.assertEqual(chat_resp.status_code, 200)
        self.assertEqual(chat_resp.json()['category'], 'storage_timing')
        self.assertEqual(MlimiMessage.objects.filter(user=self.user, farm=self.farm).count(), 2)

        page_resp = self.client.get(reverse('innovation:mlimi_advisor') + '?lang=tum')
        self.assertEqual(page_resp.status_code, 200)
        self.assertContains(page_resp, 'Kusamalira Dongo')
        self.assertContains(page_resp, 'Should I store maize in PICS bags?')

        clr_resp = self.client.post(reverse('innovation:mlimi_clear_chat'))
        self.assertEqual(clr_resp.status_code, 200)
        self.assertEqual(MlimiMessage.objects.filter(user=self.user, farm=self.farm).count(), 0)

    def test_mlimi_ag_only_guardrail_calculator_and_30_domain_kb(self):
        from unittest.mock import MagicMock, patch
        from django.test import override_settings

        engine = MlimiAIEngine(farm=self.farm, user=self.user)

        # 1. Strict off-topic refusals across EN / CH / TUM
        for q, expected_lang in (
            ('Who won the World Cup football match?', 'en'),
            ('Write me python code to sort a list', 'en'),
            ('Explain quantum entanglement in galaxies', 'en'),
            ('Ndifotokozere za mpira ndi nyimbo', 'ch'),
        ):
            r = engine.process_query(q)
            self.assertEqual(r['category'], 'off_topic', f"Expected off_topic for: {q}")
            self.assertEqual(r['lang'], expected_lang)

        # 2. Input calculator (2 acres of maize => ~0.81 ha, 1.6 bags NPK/Urea)
        calc = engine.process_query('How many bags of NPK and Urea do I need for 2 acres of maize?', force_lang='en')
        self.assertEqual(calc['category'], 'input_calculator')
        self.assertIn('0.81 ha', calc['reply'])
        self.assertIn('1.6 bag(s)', calc['reply'])

        # 3. Specialist offline knowledge domains (livestock, horticulture, diagnostics, fish)
        poultry = engine.process_query('How do I protect my chickens from Newcastle disease?', force_lang='en')
        self.assertEqual(poultry['category'], 'livestock')
        self.assertIn('Newcastle', poultry['reply'])

        tomato = engine.process_query('How do I prevent late blight in tomatoes?', force_lang='en')
        self.assertEqual(tomato['category'], 'horticulture')
        self.assertIn('Late Blight', tomato['reply'])

        yellow = engine.process_query('Why are my lower maize leaves turning yellow after heavy rain?', force_lang='en')
        self.assertEqual(yellow['category'], 'crop_diagnostics')
        self.assertIn('Waterlogging', yellow['reply'])

        fish = engine.process_query('How do I start a tilapia fish pond?', force_lang='en')
        self.assertEqual(fish['category'], 'livestock')
        self.assertIn('fingerlings', fish['reply'])

        # 4. Greeting works warmly without dumping farm size/telemetry
        greet = engine.process_query('hello')
        self.assertEqual(greet['category'], 'general_advisory')
        self.assertNotIn('3.0 ha', greet['reply'])
        self.assertNotIn('Telemetry loaded', greet['reply'])

        # 4b. Foundational definitions answer directly without dumping farm size/insurance
        ag_en = engine.process_query('what is agriculture')
        self.assertEqual(ag_en['category'], 'ag_fundamentals')
        self.assertIn('science, art, and business', ag_en['reply'])
        self.assertNotIn('3.0 ha', ag_en['reply'])
        self.assertNotIn('Insurance Shield', ag_en['reply'])
        self.assertEqual(ag_en['context_used'], [])

        ag_ch = engine.process_query('ulimi ndi chiyani?')
        self.assertEqual(ag_ch['category'], 'ag_fundamentals')
        self.assertEqual(ag_ch['lang'], 'ch')
        self.assertIn('Ulimi', ag_ch['reply'])

        rot = engine.process_query('what is crop rotation?')
        self.assertEqual(rot['category'], 'ag_fundamentals')
        self.assertIn('different crop families', rot['reply'])
        self.assertNotIn('3.0 ha', rot['reply'])

        npk = engine.process_query('what is the difference between npk and urea?')
        self.assertEqual(npk['category'], 'ag_fundamentals')
        self.assertIn('Basal fertilizer', npk['reply'])

        # 5. Mocked Gemini Hybrid LLM routing + [OFF_TOPIC] marker parsing
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            'candidates': [{'content': {'parts': [{'text': '[OFF_TOPIC] Please ask me farming or agricultural questions only!'}]}}],
        }
        with override_settings(GEMINI_API_KEY='test-key-not-real'), patch('innovation.mlimi_engine.requests.post', return_value=mock_resp):
            hyb_off = engine.process_query('What is the best laptop brand?')
            self.assertEqual(hyb_off['category'], 'off_topic')
            self.assertEqual(hyb_off['engine_mode'], 'gemini_hybrid')
            self.assertNotIn('[OFF_TOPIC]', hyb_off['reply'])

        mock_resp.json.return_value = {
            'candidates': [{'content': {'parts': [{'text': '- Space drip lines 60 cm apart for tomatoes in Mzuzu.'}]}}],
        }
        with override_settings(GEMINI_API_KEY='test-key-not-real'), patch('innovation.mlimi_engine.requests.post', return_value=mock_resp):
            hyb_ag = engine.process_query('Compare drip vs sprinkler for tomatoes in Mzuzu')
            self.assertEqual(hyb_ag['category'], 'hybrid_advisory')
            self.assertEqual(hyb_ag['engine_mode'], 'gemini_hybrid')
            self.assertIn('drip lines', hyb_ag['reply'])
