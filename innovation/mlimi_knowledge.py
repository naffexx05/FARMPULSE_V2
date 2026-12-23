"""
FarmPulse Malawi — Offline Agricultural Knowledge Base & Domain Classifier.
Supports strict agriculture-only guardrails plus 30+ agronomic, diagnostic,
livestock, horticulture, irrigation, climate-smart, and agribusiness topics so
Mlimi AI answers intelligently even when no external LLM key is configured.
"""

# ── Strict Guardrail Dictionaries ────────────────────────────────────────────

NON_AGRI_TOPICS = [
    'football', 'soccer', 'premier league', 'champions league', 'world cup',
    'messi', 'ronaldo', 'manchester united', 'arsenal', 'chelsea', 'liverpool',
    'basketball', 'nba', 'tennis', 'cricket', 'boxing', 'ufc', 'formula 1', 'f1',
    'movie', 'movies', 'film', 'netflix', 'cinema', 'hollywood', 'anime', 'cartoon',
    'music', 'song', 'lyrics', 'album', 'concert', 'rapper', 'celebrity', 'gossip',
    'tiktok', 'instagram', 'facebook drama', 'kardashian', 'taylor swift',
    'python code', 'write code', 'javascript', 'html', 'css', 'react', 'django',
    'java ', 'c++', 'programming', 'coding', 'debug my', 'algorithm', 'leetcode',
    'sql query', 'build a website', 'software bug',
    'president', 'election', 'parliament', 'politics', 'political party', 'vote for',
    'girlfriend', 'boyfriend', 'dating', 'crush', 'love advice', 'breakup', 'divorce',
    'horoscope', 'zodiac', 'astrology', 'tarot',
    'tell me a joke', 'joke', 'riddle', 'write a poem', 'bedtime story', 'rap battle',
    'bitcoin', 'crypto', 'ethereum', 'dogecoin', 'forex', 'casino', 'aviator',
    'sports betting', 'betway', 'premier bet', 'gambling',
    'video game', 'fortnite', 'minecraft', 'gta', 'playstation', 'xbox', 'call of duty',
    'fifa game', 'pubg',
    'iphone', 'macbook', 'playstation', 'netflix password', 'hack ',
    'pizza recipe', 'bake a cake', 'burger recipe', 'fashion', 'makeup', 'hairstyle',
    'who won the match', 'capital of france', 'math homework', 'solve this integral',
    'mpira', 'nyimbo', 'sewero', 'nkhani za chikondi',
]

AGRI_KEYWORDS = [
    # Core farming & crops
    'farm', 'farming', 'farmer', 'agriculture', 'agricultural', 'agronomy', 'crop', 'crops',
    'harvest', 'plant', 'planting', 'seed', 'seeds', 'seedling', 'nursery', 'germinat',
    'yield', 'acre', 'hectare', 'ha', 'field', 'garden', 'plot', 'ridge', 'ridging',
    'weed', 'weeding', 'mulch', 'mulching', 'prun', 'graft', 'spacing', 'intercrop',
    'rotation', 'fallow', 'tillage', 'plough', 'plow', 'hoe', 'dambo', 'greenhouse',
    'maize', 'corn', 'chimanga', 'ngoma', 'groundnut', 'peanut', 'mtedza', 'syaba',
    'soybean', 'soya', 'bean', 'beans', 'nyemba', 'cassava', 'chinangwa', 'mayawu',
    'rice', 'mpunga', 'sorghum', 'mapira', 'millet', 'tobacco', 'fodya', 'pigeon pea',
    'nandolo', 'cowpea', 'khobwe', 'sunflower', 'sesame', 'wheat', 'barley',
    # Horticulture & tree crops
    'tomato', 'tomatoes', 'onion', 'onions', 'cabbage', 'lettuce', 'spinach', 'rape',
    'chombo', 'mustard', 'carrot', 'pepper', 'chilli', 'chili', 'tsabola', 'eggplant',
    'okra', 'cucumber', 'watermelon', 'pumpkin', 'squash', 'garlic', 'ginger',
    'potato', 'irish potato', 'sweet potato', 'mbatata', 'yam', 'banana', 'mango',
    'avocado', 'papaya', 'pawpaw', 'citrus', 'orange', 'lemon', 'macadamia', 'coffee',
    'tea', 'sugarcane', 'cotton', 'cashew', 'moringa', 'tree', 'trees',
    # Soils, nutrients & fertilizers
    'soil', 'nthaka', 'dongo', 'loam', 'clay', 'sand', 'silt', 'ph', 'acid', 'alkaline',
    'lime', 'dolomit', 'fertilizer', 'fertiliser', 'fetereza', 'feteleza', 'urea', 'npk',
    'can', 'dap', 'compound', 'gypsum', 'nitrogen', 'phosphorus', 'potassium', 'zinc',
    'boron', 'sulphur', 'sulfur', 'micronutrient', 'manure', 'manyowa', 'compost',
    'bokashi', 'biochar', 'inoculant', 'rhizobium', 'fertility', 'erosion', 'vetiver',
    'contour', 'terracing', 'organic',
    # Pests, diseases & symptoms
    'pest', 'disease', 'insect', 'bug', 'worm', 'armyworm', 'faw', 'mbozi', 'borer',
    'stalk borer', 'stem borer', 'aphid', 'whitefly', 'thrip', 'mite', 'spider mite',
    'locust', 'termite', 'chiswe', 'weevil', 'beetle', 'cutworm', 'slug', 'snail',
    'nematode', 'blight', 'late blight', 'early blight', 'rust', 'wilt', 'rot', 'root rot',
    'mildew', 'mold', 'mould', 'fungus', 'fungal', 'virus', 'mosaic', 'streak', 'rosette',
    'spot', 'leaf spot', 'yellow', 'yellowing', 'chlorosis', 'purple', 'curling', 'curl',
    'brown', 'scorch', 'wilting', 'stunted', 'dying', 'spots', 'striga', 'kaphulika',
    'neem', 'tephrosia', 'pesticide', 'fungicide', 'herbicide', 'insecticide', 'spray',
    'knapsack', 'ipm', 'biosecurity',
    # Water, weather & climate
    'rain', 'rainfall', 'mvula', 'weather', 'climate', 'drought', 'chilala', 'dry spell',
    'flood', 'cyclone', 'heat', 'frost', 'hail', 'wind', 'season', 'forecast', 'irrigat',
    'drip', 'sprinkler', 'pump', 'solar pump', 'treadle', 'borehole', 'moisture',
    'chinyezi', 'majinji', 'waterlog', 'drainage', 'agroforestry', 'faidherbia',
    'gliricidia', 'carbon', 'el nino', 'la nina',
    # Livestock, poultry, fish & bees
    'livestock', 'animal', 'cattle', 'cow', 'cows', 'dairy', 'beef', 'bull', 'calf',
    'goat', 'goats', 'mbuzi', 'sheep', 'pig', 'pigs', 'nkhumba', 'swine', 'chicken',
    'chickens', 'nkhuku', 'poultry', 'broiler', 'layer', 'layers', 'egg', 'eggs', 'chicks',
    'duck', 'rabbit', 'kalulu', 'fish', 'tilapia', 'pond', 'aquaculture', 'nsomba',
    'bee', 'bees', 'beekeeping', 'honey', 'hive', 'apiary', 'njuchi',
    'vaccine', 'vaccinat', 'newcastle', 'gumboro', 'coccidiosis', 'mastitis', 'ecf',
    'east coast fever', 'swine fever', 'asf', 'deworm', 'tick', 'ticks', 'fodder',
    'silage', 'hay', 'feed', 'ration', 'dipping', 'khola', 'vet', 'veterinary', 'milk',
    'dairy', 'meat', 'manure',
    # Post-harvest, markets, finance & FarmPulse modules
    'market', 'msika', 'price', 'mtengo', 'sell', 'selling', 'buyer', 'vendor',
    'wholesale', 'farmgate', 'retail', 'arbitrage', 'transport', 'freight', 'truck',
    'mitundu', 'limbe', 'lunzu', 'mchesi', 'jenda', 'chinkhoma', 'admarc', 'ahcx',
    'store', 'storage', 'pics', 'hermetic', 'granary', 'nkhokwe', 'aflatoxin', 'drying',
    'moisture content', 'processing', 'value addition', 'milling', 'oil', 'flour', 'jam',
    'profit', 'phindu', 'margin', 'cost', 'budget', 'ndalama', 'break-even', 'breakeven',
    'loss', 'roi', 'loan', 'credit', 'sacco', 'vsla', 'cooperative', 'coop', 'club',
    'grant', 'subsidy', 'aip', 'insurance', 'inshuwaransi', 'payout', 'policy',
    'satellite', 'ndvi', 'vra', 'sentinel', 'drone', 'aedo', 'dado', 'extension',
    'record', 'records', 'bookkeeping', 'inventory', 'contract farming',
    # Local language generic agricultural cues
    'ulimi', 'mlimi', 'munda', 'mbewu', 'mbuto', 'kukolola', 'kugulitsa', 'kudzalidwa',
    'kupanda', 'ningapanda', 'kusunga', 'kusakaniza', 'kusazga', 'tizirombo', 'vibombo',
    'kuthira', 'kuwunika', 'matumba', 'chakurya',
]

FOLLOWUP_CUES = [
    'why', 'how much', 'how many', 'explain', 'more', 'details', 'detail',
    'step by step', 'tell me more', 'what about', 'and what', 'translate',
    'chifukwa chiyani', 'zingati', 'chonde', 'ndandanda', 'in chichewa', 'in tumbuka',
    'in english', 'simplify', 'example',
]


# ── Specialist Offline Knowledge Entries (matched by trigger phrases) ────────

KNOWLEDGE_BASE = [
    {
        'id': 'def_agriculture',
        'category': 'ag_fundamentals',
        'triggers': ['what is agriculture', 'define agriculture', 'meaning of agriculture', 'about agriculture', 'types of agriculture', 'branches of agriculture', 'agriculture is', 'importance of agriculture', 'ulimi ndi chiyani', 'ulimi ni chichi'],
        'title': 'What is Agriculture?',
        'reply': (
            "**Agriculture** is the science, art, and business of growing crops and raising animals to produce food, fiber, fuel, and income.\n\n"
            "**Main branches:**\n"
            "- **Crop production** — staples (maize, rice, cassava), legumes, vegetables, and cash crops (tea, coffee, tobacco).\n"
            "- **Livestock farming** — cattle, goats, pigs, poultry, and rabbits for meat, milk, eggs, and manure.\n"
            "- **Aquaculture & beekeeping** — fish ponds (such as tilapia) and honey production.\n"
            "- **Agroforestry & forestry** — combining trees with crops or livestock for shade, soil health, and timber.\n"
            "- **Agribusiness** — turning harvests into income through storage, processing, marketing, and finance.\n\n"
            "In Malawi, agriculture drives most livelihoods, household food security, and national exports — which is why timing rains, protecting soil health, and knowing market prices matter so much."
        ),
        'reply_ch': (
            "**Ulimi** ndi ntchito, sayansi, ndi bizinesi yolima mbewu ndi kuweta ziweto kuti tipeze chakudya, ndalama, ndi zofunika zina za moyo.\n\n"
            "**Magulu akuluakulu a ulimi:**\n"
            "- **Kulima mbewu** — chimanga, mpunga, chinangwa, mtedza, nyemba, ndi ndiwo zamasamba.\n"
            "- **Kuweta ziweto** — ng'ombe, mbuzi, nkhumba, nkhuku, ndi akalulu.\n"
            "- **Usodzi wa m'madzi & njuchi** — maiwe a nsomba (tilapia) ndi kuweta njuchi.\n"
            "- **Mitengo & nthaka (agroforestry)** — kusakaniza mitengo ndi mbewu kuti nthaka isawonongeke.\n"
            "- **Bizinesi ya ulimi** — kusunga, kukonza, ndi kugulitsa zokolola pa mtengo wabwino."
        ),
        'reply_tum': (
            "**Ulimi** ni sayansi na bizinesi ya kulima mbuto na kuweta viweto kuti tisange chakurya na ndalama.\n\n"
            "**Vyiga vikuru vya ulimi:**\n"
            "- **Kulima mbuto** — ngoma, mpunga, syaba, nyemba, na mayawu.\n"
            "- **Kuweta viweto** — ng'ombe, mbuzi, nkhumba, na nkhuku.\n"
            "- **Nsomba na njuchi** — maiwe gha nsomba na ufwegi wa njuchi.\n"
            "- **Agroforestry na bizinesi** — kusunga dongo na kuguliska zokolola pa mtengo uwemi."
        ),
        'source': '',
    },
    {
        'id': 'def_agronomy',
        'category': 'ag_fundamentals',
        'triggers': ['what is agronomy', 'define agronomy', 'agronomy', 'agronomist'],
        'title': 'What is Agronomy?',
        'reply': (
            "**Agronomy** is the science of soil management and crop production — applying biology, chemistry, weather data, and economics to help plants grow healthier and yield more.\n\n"
            "An agronomist focuses on choosing the right crop variety, balancing soil nutrients and pH, managing water, controlling pests sustainably, and maximizing profit per hectare."
        ),
        'source': '',
    },
    {
        'id': 'def_crop_rotation',
        'category': 'ag_fundamentals',
        'triggers': ['crop rotation', 'what is rotation', 'monocropping', 'mixed farming', 'intercrop vs rotation', 'shifting cultivation'],
        'title': 'Crop Rotation vs Monocropping',
        'reply': (
            "**Crop rotation** is growing different crop families on the same plot in successive seasons instead of repeating the same crop every year.\n\n"
            "- **Why it works**: Legumes (groundnuts, soybeans, beans, pigeon peas) naturally add nitrogen back into the soil, helping next season's maize spend less on fertilizer.\n"
            "- **Pest & disease break**: Breaks life cycles of soil-borne diseases, nematodes, and *Striga* witchweed.\n"
            "- **Monocropping risk**: Growing only maize year after year drains nitrogen, compacts soil, and steadily lowers yields.\n\n"
            "A classic rotation: **Year 1 Maize → Year 2 Groundnuts/Soybeans → Year 3 Maize + Pigeon Peas**."
        ),
        'source': '',
    },
    {
        'id': 'def_soil_types',
        'category': 'ag_fundamentals',
        'triggers': ['types of soil', 'soil types', 'what is loam', 'clay soil', 'sandy soil', 'what is soil', 'soil science', 'soil texture'],
        'title': 'Understanding Soil Types',
        'reply': (
            "Soils are grouped mainly by particle size — which controls drainage, moisture holding, and how well nutrients stay near roots:\n\n"
            "- **Sandy soil**: Drains very fast and warms quickly, but loses water and nitrogen easily. Needs frequent organic manure and split fertilizer dosing.\n"
            "- **Clay soil**: Holds water and nutrients tightly, but gets heavy and waterlogged in heavy rain. Good for rice; needs drainage/ridges for maize.\n"
            "- **Loam soil**: Balanced mix of sand, silt, and clay — generally the **best all-round farming soil**.\n"
            "- **Silt soil**: Smooth and fertile, holds moisture well, though prone to erosion without mulch or contour bands.\n\n"
            "Adding **compost or well-rotted manure** improves every soil type."
        ),
        'source': '',
    },
    {
        'id': 'def_seeds',
        'category': 'ag_fundamentals',
        'triggers': ['hybrid seed', 'opv', 'open pollinated', 'local seed', 'certified seed', 'types of seed', 'germination', 'what is germination'],
        'title': 'Hybrid vs Open-Pollinated (OPV) vs Local Seed',
        'reply': (
            "- **Hybrid seed**: Bred from two distinct parent lines for **high yields, uniform growth, and specific traits** (like drought tolerance). Downside: you must buy fresh seed each season because saved grain drops sharply in yield.\n"
            "- **Open-Pollinated Variety (OPV)**: Reliable certified seed where you **can save clean seed for 2–3 seasons** if kept isolated from other varieties — good for tighter budgets.\n"
            "- **Local / recycled seed**: Low upfront cost and familiar taste, but typically lower yields and higher vulnerability to pests and shorter rainy seasons.\n\n"
            "**Germination tip**: Test 10–20 seeds on a damp cloth before planting; if fewer than 80% sprout, increase seeding rate or replace the batch."
        ),
        'source': '',
    },
    {
        'id': 'def_photosynthesis',
        'category': 'ag_fundamentals',
        'triggers': ['photosynthesis', 'transpiration', 'pollination', 'chlorophyll', 'how do plants grow'],
        'title': 'How Plants Make Food & Grow',
        'reply': (
            "Plants grow using three core biological processes:\n\n"
            "- **Photosynthesis**: Leaves use **sunlight + water + CO₂** (via green chlorophyll) to produce sugars that build stems, leaves, and grain.\n"
            "- **Transpiration**: Water moves from roots through leaves into the air, cooling the plant and pulling dissolved nutrients upward.\n"
            "- **Pollination**: Pollen moves from flower male parts (e.g. maize tassel) to female parts (silks) to form seeds and cobs — extreme heat or dry spells during pollination sharply cut yields."
        ),
        'source': '',
    },
    {
        'id': 'def_farming_systems',
        'category': 'ag_fundamentals',
        'triggers': ['subsistence farming', 'commercial farming', 'precision agriculture', 'smart farming', 'conservation agriculture', 'food security', 'what is agribusiness', 'value chain', 'ai in agriculture', 'climate change'],
        'title': 'Modern Farming Systems & Concepts',
        'reply': (
            "Key concepts shaping farming today:\n\n"
            "- **Subsistence vs Commercial farming**: Subsistence focuses on feeding the household first; commercial treats the farm as a business aimed at net profit per hectare.\n"
            "- **Conservation Agriculture**: Three pillars — *minimum soil disturbance*, *permanent mulch/residue cover*, and *crop rotation/intercropping*.\n"
            "- **Precision / Smart Agriculture**: Using weather forecasts, satellite NDVI, and soil tests to apply the right input at the right place and time — saving fertilizer money.\n"
            "- **Food Security**: Reliable household access to enough safe, nutritious food year-round.\n"
            "- **Agricultural Value Chain**: Every step from seed → planting → harvest → storage → processing → transport → market buyer."
        ),
        'source': '',
    },
    {
        'id': 'def_fertilizer_types',
        'category': 'ag_fundamentals',
        'triggers': ['what is npk', 'what is urea', 'types of fertilizer', 'organic vs inorganic', 'difference between npk and urea', 'basal vs top', 'mean by npk', '23:21:0'],
        'title': 'NPK vs Urea & Organic vs Inorganic Fertilizers',
        'reply': (
            "- **NPK (e.g. 23:21:0+4S)** — *Basal fertilizer* applied at or soon after planting. Supplies **Nitrogen (N)** for growth, **Phosphorus (P)** for strong roots/flowering, and **Sulphur (S)** for protein.\n"
            "- **Urea (46% N) / CAN** — *Top-dressing* applied later (around week 3 & 6) for leafy vigor and grain fill. Never apply Urea during a dry spell — nitrogen evaporates into the air.\n"
            "- **Organic fertilizers** (compost, kraal manure, green leaf mulch) — release nutrients slowly, build soil life, and boost water retention.\n"
            "- **Best practice**: Combine **both** — organic matter makes inorganic fertilizer far more efficient."
        ),
        'source': '',
    },
    {
        'id': 'def_malawi_calendar',
        'category': 'ag_fundamentals',
        'triggers': ['farming calendar', 'planting season', 'malawi season', 'dimba', 'winter crop', 'rainy season malawi', 'when does rainy season start'],
        'title': 'Malawi Agricultural Calendar',
        'reply': (
            "Malawi has two main cropping windows:\n\n"
            "- **Main Rainy Season (Nov–Apr)**: Rain-fed maize, groundnuts, soybeans, beans, rice, cassava, tobacco, cotton, and sorghum. Planting starts once **25–30 mm** of steady rain wets the soil (often Nov in South/Centre, Nov–Dec in North).\n"
            "- **Dimba / Winter Irrigated Season (May–Sep)**: Residual moisture or irrigated dambo gardens for tomatoes, onions, cabbage, rape, Irish potatoes, green maize, and beans — typically fetching **stronger off-season prices**.\n"
            "- **Lean Season (Jan–Mar)**: Grain prices typically peak before the April/May harvest — making proper storage profitable."
        ),
        'source': '',
    },
    {
        'id': 'def_extension_greenhouse',
        'category': 'ag_fundamentals',
        'triggers': ['greenhouse', 'hydroponics', 'aedo', 'dado', 'extension worker', 'extension officer', 'weeding', 'weed control', 'soil testing'],
        'title': 'Agronomy Practices, Protected Farming & Extension',
        'reply': (
            "- **Weeding**: Keep fields weed-free especially during the first **4–6 weeks** after germination — early weeds can cut maize yields by **30–50%**.\n"
            "- **Soil Testing**: Checks pH and N-P-K levels so you stop buying fertilizers your soil doesn't need (or liming acidic ground first).\n"
            "- **Greenhouses & Hydroponics**: Grow high-value crops (tomatoes, peppers, leafy greens) year-round with tight water & pest control — highest return near urban markets.\n"
            "- **AEDO / DADO Extension**: Malawi's Agricultural Extension Development Officers provide local variety, pest-outbreak, and livestock vaccination advice."
        ),
        'source': '',
    },
    {
        'id': 'diag_yellow_leaves',
        'category': 'crop_diagnostics',
        'triggers': ['yellow leaf', 'yellow leaves', 'yellowing', 'turning yellow', 'chlorosis', 'pale leaves', 'masamba achikasu'],
        'title': 'Diagnosing Yellowing Leaves (Chlorosis)',
        'reply': (
            "**Crop Diagnostic — Yellowing Leaves:**\n\n"
            "Check *where* the yellowing starts to pinpoint the exact cause:\n"
            "- **Older / lower leaves turning yellow in a V-shape** → Classic **Nitrogen (N) deficiency**. Side-dress Urea (if soil is moist and crop is pre-tasseling) or compost tea.\n"
            "- **Youngest / top leaves yellowing between green veins** → **Iron/Zinc/Sulphur** issue, often linked to alkaline pH or poor organic matter.\n"
            "- **Whole field yellow after heavy rain** → **Waterlogging / root suffocation**. Open drainage furrows immediately before adding fertilizer (adding Urea to standing water wastes money!).\n"
            "- **Streaks/mottled yellow-white lines** → Possible **Maize Streak Virus** (spread by leafhoppers). Rogue out early infected plants."
        ),
        'source': 'DARS Field Diagnostic Key',
    },
    {
        'id': 'diag_purple_scorch',
        'category': 'crop_diagnostics',
        'triggers': ['purple leaf', 'purple leaves', 'purplish', 'burnt edge', 'scorched edge', 'brown edges', 'potassium', 'phosphorus deficiency'],
        'title': 'Nutrient Deficiency Signs (P & K)',
        'reply': (
            "**Crop Diagnostic — Purple or Scorched Leaf Margins:**\n\n"
            "- **Purple/reddish lower leaves (young plants)** → **Phosphorus (P) deficiency** or acidic soil locking up P. Check soil pH (target 5.8–7.0) and apply basal NPK/TSP or well-rotted manure.\n"
            "- **Brown/scorched outer leaf edges ('firing')** → **Potassium (K) deficiency**, reducing drought tolerance and stalk strength. Incorporate wood ash, crop residue, or K-bearing fertilizer.\n"
            "- **Stunted plants with weak stems** → Test soil pH and add organic compost before next season."
        ),
        'source': 'Chitedze Soil Fertility Guide',
    },
    {
        'id': 'diag_wilt_rot',
        'category': 'crop_diagnostics',
        'triggers': ['wilting', 'wilt', 'drooping', 'root rot', 'damping off', 'collar rot', 'stem rot', 'kuwola', 'kufota'],
        'title': 'Wilting, Root Rot & Damping-Off Management',
        'reply': (
            "**Crop Diagnostic — Wilting & Root Rot:**\n\n"
            "- **Wilts in midday heat, recovers overnight** → Mild moisture stress. Mulch ridges and deepen root-zone infiltration.\n"
            "- **Stays wilted even in moist soil** → Suspect **Bacterial/Fusarium Wilt** or **Root Rot**. Cut the stem base: dark vascular rings confirm wilt.\n"
            "- **Action**: Remove and destroy infected plants (do **not** compost!), avoid overhead watering in evenings, rotate away from the same crop family for 2–3 seasons, and ensure raised well-drained beds."
        ),
        'source': 'Integrated Disease Management Manual',
    },
    {
        'id': 'crop_tomato',
        'category': 'horticulture',
        'triggers': ['tomato', 'tomatoes', 'matimati'],
        'title': 'Tomato Production & Late Blight Defense',
        'reply': (
            "**Tomato Production Guide (Malawi):**\n\n"
            "- **Nursery & Transplanting**: Raise seedlings on raised beds for 3–4 weeks (15–20 cm tall). Harden off 5 days before transplanting at 60 × 45 cm spacing.\n"
            "- **Staking & Pruning**: Stake plants early and prune lower leaves touching soil to cut fungal splash and boost air circulation.\n"
            "- **Blight Control (especially rainy/cool seasons)**: Watch for dark water-soaked patches (**Late Blight**). Space well, water at root level (never wet leaves late afternoon), rotate with onions/maize, and consult your AEDO on approved preventative fungicides (e.g. Mancozeb/Copper per label)."
        ),
        'source': 'Malawi Horticulture Extension Guide',
    },
    {
        'id': 'crop_onion_cabbage',
        'category': 'horticulture',
        'triggers': ['onion', 'onions', 'cabbage', 'anyenzi', 'kabichi', 'spinach', 'rape', 'pepper', 'chilli', 'chili', 'vegetable', 'vegetables', 'horticulture'],
        'title': 'High-Value Vegetable Production (Onions, Cabbage, Peppers)',
        'reply': (
            "**High-Value Vegetable Essentials:**\n\n"
            "- **Onions**: Full sun, loose sandy-loam beds, light frequent watering until bulbs mature — stop watering 2–3 weeks before harvest so necks cure cleanly for storage.\n"
            "- **Cabbage**: Watch for Diamondback Moth (scout undersides weekly; use Bt or neem bio-spray early). Consistent moisture prevents splitting heads.\n"
            "- **Peppers / Chillies**: High margin per m²; avoid over-applying nitrogen (produces leaves, fewer pods). Rotate away from tomatoes/potatoes (same Solanaceae family)."
        ),
        'source': 'Malawi Horticulture Extension Guide',
    },
    {
        'id': 'crop_potato_sweet',
        'category': 'horticulture',
        'triggers': ['irish potato', 'potato', 'potatoes', 'sweet potato', 'mbatata', 'ofsp'],
        'title': 'Irish & Sweet Potato Cultivation',
        'reply': (
            "**Potato & Orange-Fleshed Sweet Potato (OFSP) Guide:**\n\n"
            "- **Irish Potatoes**: Best in cooler highlands (Dedza, Ntcheu, Mzuzu, Kirk Range). Use clean certified tubers (never cracked/sprouting market waste), earth up ridges twice to prevent greening, and monitor aggressively for Late Blight.\n"
            "- **Sweet Potatoes (OFSP)**: Drought-hardy, vitamin-A rich. Plant disease-free vine cuttings (30 cm) on ridges 90 cm apart. Great diversification crop when maize rains are erratic."
        ),
        'source': 'CIP / DARS Malawi Guide',
    },
    {
        'id': 'crop_rice',
        'category': 'field_crops',
        'triggers': ['rice', 'mpunga', 'kilombero', 'paddy'],
        'title': 'Rice Cultivation & Bunding',
        'reply': (
            "**Rice Farming Guide (Malawi Schemes & Dambo):**\n\n"
            "- **Varieties**: Kilombero, Faya 14M69, or early-maturing NERICA for upland plots.\n"
            "- **Water Control**: Level plots and repair bunds before rains; keep 2–5 cm shallow standing water (intermittent wet-dry saves water and strengthens roots).\n"
            "- **Transplanting**: 2–3 week seedlings at 20 × 20 cm spacing (1–2 seedlings/hill) beats broadcasting for both yield and weeding efficiency.\n"
            "- **Harvest**: Drain field 10–14 days pre-harvest and reap at ~80–85% golden panicles to minimize shattering."
        ),
        'source': 'DARS Rice Agronomy Guide',
    },
    {
        'id': 'crop_cassava',
        'category': 'field_crops',
        'triggers': ['cassava', 'chinangwa', 'mayawu', 'mosaic', 'brown streak'],
        'title': 'Cassava & Mosaic Disease Defense',
        'reply': (
            "**Cassava Resilience Guide:**\n\n"
            "- **Top Varieties**: Sauti, Manyokola, Mbundumali (tolerant/high-yielding).\n"
            "- **Clean Planting Material**: Cut 20–25 cm stakes from **healthy, middle-stem** mature plants — avoid twisted/yellow-mottled stems (**Cassava Mosaic Virus** or **Brown Streak**).\n"
            "- **Weed Early**: Keep clean during the first 12 weeks until canopy closes; cassava then withstands severe dry spells better than almost any staple."
        ),
        'source': 'IITA / DARS Malawi',
    },
    {
        'id': 'crop_tobacco',
        'category': 'field_crops',
        'triggers': ['tobacco', 'fodya', 'burley', 'flue cured', 'curing barn'],
        'title': 'Tobacco Management & Grading Basics',
        'reply': (
            "**Tobacco Management & Quality Tips:**\n\n"
            "- **Rotation**: Never plant tobacco twice on the same plot — rotate with grass/maize/legumes to cut root-knot nematodes.\n"
            "- **Topping & Suckering**: Top cleanly at button/early flower stage and remove suckers promptly to drive leaf weight and nicotine balance.\n"
            "- **Curing & Hygiene**: Maintain steady airflow (prevent barn rot in humid weeks), cure leaves strictly by ripeness, and grade uniformly before auction delivery to maximize price."
        ),
        'source': 'ARET / Malawi Tobacco Extension',
    },
    {
        'id': 'crop_legumes_minor',
        'category': 'field_crops',
        'triggers': ['pigeon pea', 'nandolo', 'cowpea', 'khobwe', 'sunflower', 'sesame', 'sorghum', 'mapira', 'millet', 'cotton', 'rosette'],
        'title': 'Drought-Hardy Legumes, Oilseeds & Dryland Crops',
        'reply': (
            "**Climate-Smart Dryland Crops (Malawi):**\n\n"
            "- **Pigeon Peas (*Nandolo*)**: Deep taproot survives drought, fixes N, provides fuelwood + grain. Intercrop smoothly with maize in wide spacing.\n"
            "- **Cowpeas (*Khobwe*)**: Fast 70–90 day protein + leafy relish (*chigwada*); ideal late-rain backup.\n"
            "- **Sorghum & Millet**: Outperform maize below 600 mm annual rain (Lower Shire / Salima / Balaka).\n"
            "- **Groundnut Rosette Tip**: Plant early at dense spacing (75 × 10–15 cm) to suppress aphids that spread rosette virus.\n"
            "- **Sunflower / Sesame**: Low fertilizer need with rising edible-oil demand."
        ),
        'source': 'DARS Dryland Systems Guide',
    },
    {
        'id': 'crop_tree_cash',
        'category': 'tree_crops',
        'triggers': ['banana', 'mango', 'avocado', 'macadamia', 'coffee', 'tea', 'sugarcane', 'citrus', 'orange', 'lemon', 'papaya', 'pawpaw', 'fruit tree', 'orchard'],
        'title': 'Fruit Trees, Coffee, Tea & Macadamia',
        'reply': (
            "**Perennial & Tree Crop Management:**\n\n"
            "- **Planting Pits**: Dig 60 × 60 × 60 cm holes 1 month before rains; mix topsoil with 1–2 buckets well-rotted manure.\n"
            "- **Bananas**: Keep 3 stems per mat (mother, daughter, follower) and watch for Bunchy Top Virus (use tissue-culture/clean suckers).\n"
            "- **Macadamia / Coffee / Avocado**: Mulch inside the drip line (keep mulch 10 cm off the trunk to prevent collar rot), prune dead/crossing branches post-harvest, and establish windbreaks in highlands."
        ),
        'source': 'Malawi Perennial Crops Guide',
    },
    {
        'id': 'livestock_poultry',
        'category': 'livestock',
        'triggers': ['chicken', 'chickens', 'poultry', 'broiler', 'layer', 'layers', 'egg', 'eggs', 'nkhuku', 'newcastle', 'gumboro', 'coccidiosis', 'chicks', 'duck'],
        'title': 'Poultry Management (Broilers, Layers & Local Chickens)',
        'reply': (
            "**Poultry Management Essentials (Malawi):**\n\n"
            "- **Housing**: Dry, draft-free, well-ventilated *khola* with clean wood-shavings/rice-husk litter (replace wet spots immediately to stop coccidiosis).\n"
            "- **Brooding (Day 1–14)**: Warmth (~32°C week 1, dropping ~3°C/week), clean lukewarm water with glucose/electrolytes on arrival, starter mash always available.\n"
            "- **Vaccination (Critical!)**: Follow vet schedule — **Newcastle Disease** (eye-drop / drinking water; protects village flocks from wipeouts!) and **Gumboro / Fowl Pox** as advised by your district vet officer.\n"
            "- **Biosecurity**: Footbath at door, isolate new birds for 14 days, clean drinkers daily."
        ),
        'source': 'DAHLD Malawi Poultry Guide',
    },
    {
        'id': 'livestock_goats',
        'category': 'livestock',
        'triggers': ['goat', 'goats', 'mbuzi', 'sheep'],
        'title': 'Goat Farming & Disease Prevention',
        'reply': (
            "**Smallholder Goat Production (Malawi):**\n\n"
            "- **Raised Slatted Housing**: Keeps goats dry and cuts foot-rot, worms, and pneumonia sharply during rains.\n"
            "- **Feeding**: Combine grazing with protein browse (*Leucaena*, *Gliricidia*, groundnut haulms, pigeon-pea leaves) + mineral lick + fresh clean water.\n"
            "- **Health**: Routine deworming before and after rainy season, hoof trimming, and tick checks inside ears/udder. Rotate bucks every 2 years to prevent inbreeding."
        ),
        'source': 'DAHLD Livestock Extension',
    },
    {
        'id': 'livestock_cattle_pigs',
        'category': 'livestock',
        'triggers': ['cattle', 'cow', 'cows', 'dairy', 'beef', 'bull', 'calf', 'milk', 'east coast fever', 'ecf', 'tick', 'pig', 'pigs', 'nkhumba', 'swine', 'asf', 'rabbit', 'kalulu', 'silage', 'fodder'],
        'title': 'Cattle, Dairy & Pig Biosecurity',
        'reply': (
            "**Livestock Health & Biosecurity Guide:**\n\n"
            "- **Dairy & Beef Cattle**: Plant *Napier grass* + legume fodder banks for dry-season feed (or make silage). Strictly dip/spray regularly against ticks to prevent **East Coast Fever (ECF)**; wash udders before milking to avoid mastitis.\n"
            "- **Pigs (African Swine Fever — ASF Warning!)**: ASF has **no cure or vaccine**. Build strong fencing (zero free-range roaming), **never feed untreated swill/kitchen scraps containing pork**, disinfect boots, and keep traders out of pig pens.\n"
            "- **Rabbits**: Cool shaded hutches, dry clean hay/greens (avoid wet dew-soaked grass), clean water daily."
        ),
        'source': 'DAHLD Malawi Biosecurity Bulletin',
    },
    {
        'id': 'livestock_fish_bees',
        'category': 'livestock',
        'triggers': ['fish', 'tilapia', 'pond', 'aquaculture', 'nsomba', 'bee', 'bees', 'beekeeping', 'honey', 'hive', 'apiary', 'njuchi'],
        'title': 'Fish Farming (Tilapia) & Beekeeping',
        'reply': (
            "**Integrated Aquaculture & Beekeeping:**\n\n"
            "- **Tilapia Fish Ponds**: Clay-lined ponds holding water year-round; green up water naturally with compost/manure crib before stocking fingerlings (2–3 fish/m²). Supplement with maize bran + soy/leaf meal twice daily, keep predators out with netting.\n"
            "- **Beekeeping**: Place shaded Kenyan Top-Bar Hives near flowering trees (*miombo*, *moringa*, sunflower, avocado) and clean water, away from pesticide-sprayed fields. Harvest honey cleanly at dusk without destroying brood combs."
        ),
        'source': 'Malawi Fisheries & Forestry Extension',
    },
    {
        'id': 'irrigation_water',
        'category': 'irrigation',
        'triggers': ['irrigation', 'irrigat', 'drip', 'solar pump', 'treadle', 'borehole', 'sprinkler', 'rainwater', 'water harvest', 'dambo'],
        'title': 'Irrigation & Rainwater Harvesting',
        'reply': (
            "**Smart Irrigation & Water Efficiency:**\n\n"
            "- **Drip Irrigation**: Cuts water use by **40–60%** and keeps leaves dry (less blight!). Ideal for tomatoes, onions, peppers, and small dry-season plots.\n"
            "- **Timing**: Water early morning (06:00–08:30) or late afternoon to minimize evaporation.\n"
            "- **Rainwater Harvesting**: Check-dams, contour bunds, *zai*/*Sasakawa* planting pits, and roof-to-tank storage turn short intense storms into weeks of reserve soil moisture.\n"
            "- **Solar vs Treadle Pump**: Low-lift solar pumps eliminate recurring diesel/petrol costs on dambo gardens."
        ),
        'source': 'Malawi Irrigation Engineering Note',
    },
    {
        'id': 'organic_climate_smart',
        'category': 'climate_smart',
        'triggers': ['compost', 'bokashi', 'biochar', 'agroforestry', 'faidherbia', 'gliricidia', 'vetiver', 'erosion', 'contour', 'organic', 'biopesticide', 'tephrosia', 'manure tea', 'climate smart', 'carbon'],
        'title': 'Regenerative & Climate-Smart Practices',
        'reply': (
            "**Climate-Smart & Low-Cost Organic Practices:**\n\n"
            "- **Agroforestry (*Msangu* / *Faidherbia albida*)**: Drops nitrogen-rich leaves right when maize starts growing, restoring tired soils over time.\n"
            "- **Soil Erosion Control**: Plant **vetiver grass strips** along field contours to trap runoff soil and raise water infiltration.\n"
            "- **Compost / Mbeya Manure**: Layer dry stalks (carbon) + green leaves/manure (nitrogen) + topsoil + ash; keep damp like a wrung sponge and turn every 2–3 weeks.\n"
            "- **Botanical Sprays**: Crushed **Neem**, **Tephrosia vogelii**, or **chili-garlic-soap** sprays control soft-bodied aphids & early caterpillars cheaply (spray at dusk to protect bees!)."
        ),
        'source': 'Malawi Conservation Agriculture Handbook',
    },
    {
        'id': 'post_harvest_aflatoxin',
        'category': 'post_harvest',
        'triggers': ['aflatoxin', 'mold', 'mould', 'drying', 'moisture content', 'value addition', 'processing', 'milling', 'sheller', 'tarpaulin', 'grain'],
        'title': 'Post-Harvest Quality & Aflatoxin Prevention',
        'reply': (
            "**Post-Harvest Quality & Aflatoxin Defense:**\n\n"
            "- **Never Dry Directly on Bare Soil**: Use clean tarpaulins, raised racks, or mats — soil fungi contaminate groundnuts and maize with deadly **aflatoxin** (which loses export/buyer contracts!).\n"
            "- **Target Moisture**: Dry grain below **13% moisture** (groundnuts ~9–10%) before bagging.\n"
            "- **Sort Ruthlessly**: Separate cracked, discolored, or moldy kernels before storage or milling.\n"
            "- **Value Addition**: Shelling, grading by size, peanut butter/oil pressing, or solar-drying vegetables multiplies farmgate revenue over raw harvest sales."
        ),
        'source': 'NASFAM / Malawi Quality Standards',
    },
    {
        'id': 'agribusiness_finance',
        'category': 'agribusiness',
        'triggers': ['loan', 'credit', 'sacco', 'vsla', 'village bank', 'cooperative', 'coop', 'club', 'record', 'records', 'bookkeeping', 'budget', 'contract farming', 'grant', 'aip', 'subsidy', 'business plan'],
        'title': 'Agribusiness, Cooperatives & Agricultural Finance',
        'reply': (
            "**Agribusiness & Credit Readiness Guide:**\n\n"
            "- **Keep Simple Farm Records**: Track 4 columns every season — *Date · Item · Cash Spent · Cash Earned*. Lenders and cooperatives trust documented farmers first!\n"
            "- **Sell Collectively via a Club/Cooperative**: Pooling 50–100+ bags unlocks bulk transport (lower MWK/kg freight), input discounts, and direct processor/miller contracts.\n"
            "- **Financing Options**: Start with **VSLAs / SACCOs** for flexible input cash before peak season, match loan maturity strictly to harvest sale timing, and **never borrow without verifying your Break-Even Price** in the FarmPulse Crop Planner."
        ),
        'source': 'FarmPulse Agribusiness Guide',
    },
]


def is_greeting_or_meta(msg: str) -> bool:
    clean = msg.strip().lower().rstrip('?!.')
    exact = {
        'hi', 'hello', 'hey', 'good morning', 'good afternoon', 'good evening',
        'moni', 'monile', 'muli bwanji', 'muli wuli', 'zikomo', 'yewo', 'thanks',
        'thank you', 'help', 'who are you', 'what can you do', 'ndiwani', 'ndiwe yani',
    }
    return clean in exact or any(clean.startswith(p) for p in ('who are you', 'what can you do', 'how can you help'))


def is_short_followup(msg: str) -> bool:
    clean = msg.strip().lower()
    if len(clean.split()) > 6:
        return False
    return any(c in clean for c in FOLLOWUP_CUES)


def has_agri_signal(msg: str) -> bool:
    return any(k in msg for k in AGRI_KEYWORDS)


def is_clearly_non_agri(msg: str) -> bool:
    if has_agri_signal(msg):
        return False
    return any(t in msg for t in NON_AGRI_TOPICS)


def match_knowledge_entry(msg: str):
    """Score exact phrase hits higher than single keywords so specific questions match cleanly."""
    best_entry = None
    best_score = 0
    for entry in KNOWLEDGE_BASE:
        score = 0
        for t in entry['triggers']:
            if t in msg:
                # Longer multi-word triggers win over incidental single words
                score += 1 + len(t.split())
        if score > best_score:
            best_score = score
            best_entry = entry
    return best_entry if best_score > 0 else None
