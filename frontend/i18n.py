"""The app's language: English, French or Simplified Chinese.

t("Net sales") returns the text in the session's language (English text is the key; anything not in the catalog
stays English). The language comes from ?lang=fr|zh in the address, the Settings page, or DEFAULT_LANGUAGE.
Money is formatted with the language's conventions (Babel); amounts stay in US dollars.
"""

from __future__ import annotations

import streamlit as st

LANGUAGES = {"en": "English", "fr": "Français", "zh": "中文（简体）"}
LOCALES = {"en": "en_US", "fr": "fr_FR", "zh": "zh_Hans_CN"}


def lang() -> str:
    try:
        chosen = st.session_state.get("lang")
    except Exception:  # noqa: BLE001  (outside a Streamlit run)
        chosen = None
    if chosen in LANGUAGES:
        return chosen
    import config
    return config.get_settings().default_language


def set_lang(code: str) -> None:
    if code in LANGUAGES:
        st.session_state.lang = code


def apply_query_param() -> None:
    """?lang=fr or ?lang=zh in the address picks the language (bookmarkable)."""
    try:
        code = st.query_params.get("lang")
    except Exception:  # noqa: BLE001
        return
    if code in LANGUAGES and "lang" not in st.session_state:
        st.session_state.lang = code


def t(text: str) -> str:
    code = lang()
    if code == "en":
        return text
    entry = CATALOG.get(text)
    return entry[1 if code == "zh" else 0] if entry else text


def money(x, decimals: int = 0) -> str:
    """Dollars in the session's language: $1,235 / 1 235 $US / US$1,235."""
    from utils.money import format_money
    code = lang()
    if code == "en" or x is None:
        return format_money(x, decimals)
    from babel import Locale
    from babel.numbers import format_currency
    loc = LOCALES[code]
    pattern = Locale.parse(loc).currency_formats["standard"].pattern
    if decimals == 0:
        pattern = pattern.replace(".00", "")
    return format_currency(round(float(x), decimals), "USD", format=pattern, locale=loc, currency_digits=False)


# English -> (French, Simplified Chinese)
CATALOG: dict[str, tuple[str, str]] = {
    # navigation and sidebar
    "Overview": ("Vue d'ensemble", "概览"),
    "Items": ("Articles", "商品"),
    "Expenses": ("Dépenses", "支出"),
    "Refunds": ("Remboursements", "退款"),
    "Forecast": ("Prévisions", "预测"),
    "Seasonality": ("Saisonnalité", "季节性"),
    "Reports": ("Rapports", "报表"),
    "Settings": ("Paramètres", "设置"),
    "Privacy Policy": ("Politique de confidentialité", "隐私政策"),
    "Terms of Service": ("Conditions d'utilisation", "服务条款"),
    "Data": ("Données", "数据"),
    "Transaction CSVs": ("CSV des transactions", "交易 CSV 文件"),
    "Item CSVs": ("CSV des articles", "商品 CSV 文件"),
    "Select every file in the folder at once (Ctrl/Cmd+A). Re-uploading a month is safe: duplicates are dropped.":
        ("Sélectionnez tous les fichiers du dossier d'un coup (Ctrl/Cmd+A). Renvoyer un mois est sans risque : "
         "les doublons sont ignorés.", "一次选择文件夹中的所有文件（Ctrl/Cmd+A）。重复上传某个月份是安全的：重复记录会被忽略。"),
    "Period": ("Période", "时间段"),
    "Date range": ("Plage de dates", "日期范围"),
    "Rolling average (days)": ("Moyenne mobile (jours)", "移动平均（天）"),
    "Local mode: accounts are off. Add Supabase keys to turn on sign-in.":
        ("Mode local : les comptes sont désactivés. Ajoutez les clés Supabase pour activer la connexion.",
         "本地模式：账户功能已关闭。添加 Supabase 密钥即可启用登录。"),
    "Welcome to Databased": ("Bienvenue sur Databased", "欢迎使用 Databased"),
    "Upload your Square exports to get started": ("Importez vos exports Square pour commencer", "上传您的 Square 导出文件即可开始"),
    "Open the Data panel in the sidebar and select every CSV in your transactions and items folders.":
        ("Ouvrez le panneau Données dans la barre latérale et sélectionnez tous les CSV de vos dossiers transactions et "
         "articles.", "打开侧边栏的“数据”面板，选择交易和商品文件夹中的所有 CSV 文件。"),
    "Everything else — sales, rolling averages, refunds, forecasts and the AI analyst — updates automatically from those files.":
        ("Tout le reste (ventes, moyennes mobiles, remboursements, prévisions et l'analyste IA) se met à jour "
         "automatiquement à partir de ces fichiers.", "其余所有内容（销售额、移动平均、退款、预测和 AI 分析师）都会根据这些文件自动更新。"),
    # account
    "Sign in": ("Se connecter", "登录"),
    "Sign out": ("Se déconnecter", "退出登录"),
    "Email": ("E-mail", "电子邮件"),
    "Password": ("Mot de passe", "密码"),
    "Confirm password": ("Confirmer le mot de passe", "确认密码"),
    "Your name": ("Votre nom", "您的姓名"),
    "Business name": ("Nom de l'entreprise", "商家名称"),
    "Create account": ("Créer un compte", "创建账户"),
    "New here? Create an account": ("Nouveau ? Créez un compte", "新用户？创建账户"),
    "Forgot your password?": ("Mot de passe oublié ?", "忘记密码？"),
    "Reset your password": ("Réinitialiser votre mot de passe", "重置密码"),
    "We'll email you a 6-digit code.": ("Nous vous enverrons un code à 6 chiffres par e-mail.", "我们会通过电子邮件向您发送 6 位验证码。"),
    "Email me a code": ("M'envoyer un code", "给我发送验证码"),
    "6-digit code": ("Code à 6 chiffres", "6 位验证码"),
    "New password": ("Nouveau mot de passe", "新密码"),
    "Confirm new password": ("Confirmer le nouveau mot de passe", "确认新密码"),
    "Set new password and sign in": ("Définir le mot de passe et se connecter", "设置新密码并登录"),
    "← Back to sign in": ("← Retour à la connexion", "← 返回登录"),
    "Welcome": ("Bienvenue", "欢迎"),
    "Name your business to set up your dashboard.": ("Nommez votre entreprise pour configurer votre tableau de bord.", "为您的商家命名以设置仪表板。"),
    "Create business": ("Créer l'entreprise", "创建商家"),
    "Business": ("Entreprise", "商家"),
    # overview
    "Sales summary": ("Résumé des ventes", "销售摘要"),
    "Net sales trend": ("Tendance des ventes nettes", "净销售额趋势"),
    "Category mix by month": ("Répartition par catégorie et par mois", "按月的品类构成"),
    "Net sales, last 4 months in range": ("Ventes nettes, 4 derniers mois de la période", "净销售额，所选范围内最近 4 个月"),
    "Upload item exports to see category mix.": ("Importez les exports d'articles pour voir la répartition par catégorie.", "上传商品导出文件以查看品类构成。"),
    "Sales by weekday": ("Ventes par jour de la semaine", "按星期的销售额"),
    "Average per open day, this period vs prior": ("Moyenne par jour d'ouverture, cette période vs la précédente", "每个营业日平均值，本期与上期对比"),
    "Top categories": ("Principales catégories", "热门品类"),
    "Share of item net sales": ("Part des ventes nettes d'articles", "商品净销售额占比"),
    "Upload item exports.": ("Importez les exports d'articles.", "请上传商品导出文件。"),
    "Ask why": ("Demander pourquoi", "询问原因"),
    "Busiest hours": ("Heures les plus chargées", "最繁忙时段"),
    "Net sales by hour of day": ("Ventes nettes par heure", "按小时的净销售额"),
    "Ask": ("Demander", "提问"),
    "Monthly net sales": ("Ventes nettes mensuelles", "月度净销售额"),
    "This year and last year": ("Cette année et l'an dernier", "今年与去年"),
    "Dining option": ("Option de service", "就餐方式"),
    "Share of payments": ("Part des paiements", "付款占比"),
    "Payment method": ("Moyen de paiement", "支付方式"),
    "Share of amount collected": ("Part du montant encaissé", "收款金额占比"),
    "Upload transaction exports in the sidebar to see the overview.":
        ("Importez les exports de transactions dans la barre latérale pour voir la vue d'ensemble.", "在侧边栏上传交易导出文件以查看概览。"),
    # items
    "Item performance": ("Performance des articles", "商品表现"),
    "Upload item exports in the sidebar to see item performance.":
        ("Importez les exports d'articles dans la barre latérale pour voir leur performance.", "在侧边栏上传商品导出文件以查看商品表现。"),
    "Units sold": ("Unités vendues", "销售数量"),
    "Item net sales": ("Ventes nettes d'articles", "商品净销售额"),
    "Est. item margin": ("Marge estimée des articles", "预计商品毛利"),
    "Distinct items": ("Articles différents", "不同商品数"),
    "Flagged items": ("Articles signalés", "已标记商品"),
    "Top items": ("Meilleurs articles", "热销商品"),
    "Ranked over the selected period": ("Classés sur la période choisie", "按所选时间段排名"),
    "Rank by": ("Classer par", "排序依据"),
    "Category share": ("Part par catégorie", "品类占比"),
    "Sells well, earns little": ("Se vend bien, rapporte peu", "畅销但利润低"),
    "Top-quartile volume, bottom-quartile margin per unit": ("Volume du quartile supérieur, marge unitaire du quartile inférieur", "销量居前四分之一，单位毛利居后四分之一"),
    "No items flagged with the current cost assumptions.": ("Aucun article signalé avec les hypothèses de coût actuelles.", "按当前成本假设，没有被标记的商品。"),
    "Item trend": ("Tendance par article", "商品趋势"),
    "Every item": ("Tous les articles", "全部商品"),
    "Units, sales and estimated margin. Margin uses the cost % per category below.":
        ("Unités, ventes et marge estimée. La marge utilise le % de coût par catégorie ci-dessous.", "数量、销售额和预计毛利。毛利按下方各品类的成本百分比计算。"),
    "Ingredient and packaging cost as a share of each category's net sales. Square exports don't include costs, so these are estimates until ingredient costing is added.":
        ("Coût des ingrédients et de l'emballage en part des ventes nettes de chaque catégorie. Les exports Square "
         "n'incluent pas les coûts : ce sont des estimations.", "原料和包装成本占各品类净销售额的比例。Square 导出文件不含成本，因此这些是估计值。"),
    # expenses
    "Add expense": ("Ajouter une dépense", "添加支出"),
    "Describe the purchase in plain language, or attach a receipt": ("Décrivez l'achat en langage courant ou joignez un reçu", "用日常语言描述这笔采购，或附上收据"),
    "Describe it": ("Décrivez-la", "描述一下"),
    "Draft it": ("Préparer le brouillon", "生成草稿"),
    "Nothing reaches the books until you confirm the draft.": ("Rien n'est enregistré tant que vous ne confirmez pas le brouillon.", "确认草稿之前，不会记入账簿。"),
    "Draft purchase": ("Brouillon d'achat", "采购草稿"),
    "Edit anything, then confirm": ("Modifiez si besoin, puis confirmez", "可随意修改，然后确认"),
    "Vendor": ("Fournisseur", "供应商"),
    "Date": ("Date", "日期"),
    "Receipt total stated": ("Total indiqué sur le reçu", "收据所列总额"),
    "Post anyway": ("Enregistrer quand même", "仍然记账"),
    "Posts as Estimated, using the stated total for any gap": ("Enregistre comme estimation, l'écart étant couvert par le total indiqué", "按估计值记账，差额以所列总额补足"),
    "Confirm and post": ("Confirmer et enregistrer", "确认并记账"),
    "Discard": ("Abandonner", "放弃"),
    "Expenses in period": ("Dépenses de la période", "本期支出"),
    "Share of net sales": ("Part des ventes nettes", "占净销售额比例"),
    "Estimated": ("Estimée", "估计"),
    "Confirmed": ("Confirmée", "已确认"),
    "Document-backed": ("Justifiée par un document", "有凭证"),
    "Expense book": ("Registre des dépenses", "支出账簿"),
    "Recurring costs spread evenly by day; one-time costs land on their date":
        ("Coûts récurrents répartis uniformément par jour ; coûts ponctuels à leur date", "经常性费用按天平均分摊；一次性费用计入发生当天"),
    "Sample data": ("Données d'exemple", "示例数据"),
    "Load placeholder cafe expenses, all marked Estimated": ("Charger des dépenses d'exemple, toutes estimées", "载入示例咖啡馆支出，全部标记为估计"),
    "Clear": ("Effacer", "清空"),
    "Receipts": ("Reçus", "收据"),
    "Receipt": ("Reçu", "收据"),
    "Open receipt": ("Ouvrir le reçu", "打开收据"),
    "Download expenses CSV": ("Télécharger les dépenses (CSV)", "下载支出 CSV"),
    "Load expenses CSV": ("Charger un CSV de dépenses", "载入支出 CSV"),
    "Where the money goes": ("Où va l'argent", "资金去向"),
    "Allocated to the selected period": ("Réparti sur la période choisie", "分摊到所选时间段"),
    # refunds
    "Refunded": ("Remboursé", "已退款"),
    "Refund rate": ("Taux de remboursement", "退款率"),
    "Same-day refunds": ("Remboursements le jour même", "当日退款"),
    "Matched to payment": ("Rapprochés d'un paiement", "已匹配付款"),
    "No refunds in this period": ("Aucun remboursement sur cette période", "本时间段内没有退款"),
    "Try a longer period from the sidebar.": ("Essayez une période plus longue dans la barre latérale.", "请在侧边栏选择更长的时间段。"),
    "Refunds over time": ("Remboursements dans le temps", "退款变化"),
    "Monthly amount refunded and count": ("Montant et nombre de remboursements par mois", "每月退款金额与笔数"),
    "Why refunds happen": ("Pourquoi les remboursements", "退款原因"),
    "By reason, amount refunded": ("Par motif, montant remboursé", "按原因统计的退款金额"),
    "When refunds happen": ("Quand ont lieu les remboursements", "退款发生时间"),
    "Count by daypart, selected period": ("Nombre par moment de la journée, période choisie", "按时段统计的笔数（所选时间段）"),
    "Refund log": ("Journal des remboursements", "退款记录"),
    "Each refund linked to its original payment": ("Chaque remboursement relié à son paiement d'origine", "每笔退款都关联到原始付款"),
    "Upload transaction exports to see refunds.": ("Importez les exports de transactions pour voir les remboursements.", "上传交易导出文件以查看退款。"),
    # forecast
    "Demand forecast for prep and staffing": ("Prévision de la demande pour la préparation et le personnel", "用于备货和排班的需求预测"),
    "Upload transaction exports to forecast.": ("Importez les exports de transactions pour établir des prévisions.", "上传交易导出文件以进行预测。"),
    "Model": ("Modèle", "模型"),
    "How the forecast is made. The Compare models card below scores each one on your data.":
        ("Méthode de prévision. La carte Comparer les modèles ci-dessous évalue chacun sur vos données.", "预测方法。下方的“比较模型”卡片会用您的数据为每个模型打分。"),
    "Horizon": ("Horizon", "预测周期"),
    "Expected transactions": ("Transactions attendues", "预计交易数"),
    "Busiest expected day": ("Jour le plus chargé prévu", "预计最繁忙的一天"),
    "Backtest error (MAPE)": ("Erreur de backtest (MAPE)", "回测误差（MAPE）"),
    "Daily net sales forecast": ("Prévision des ventes nettes quotidiennes", "每日净销售额预测"),
    "Next week: expected transactions": ("Semaine prochaine : transactions attendues", "下周：预计交易数"),
    "By weekday and daypart, for staffing and prep": ("Par jour et moment de la journée, pour le personnel et la préparation", "按星期和时段，用于排班和备货"),
    "Prep list: expected units next 7 days": ("Liste de préparation : unités attendues sur 7 jours", "备货清单：未来 7 天预计数量"),
    "Upload item exports for an item-level prep list.": ("Importez les exports d'articles pour une liste par article.", "上传商品导出文件以获得按商品的备货清单。"),
    "Compare models": ("Comparer les modèles", "比较模型"),
    "Each model forecasts the last four stretches of up to 28 days from just before each, scored against what actually sold. Lower error is better.":
        ("Chaque modèle prévoit les quatre dernières périodes de 28 jours au plus, puis est comparé aux ventes réelles. "
         "Plus l'erreur est faible, mieux c'est.", "每个模型对最近四段（每段最多 28 天）进行预测，并与实际销售对比。误差越小越好。"),
    # seasonality
    "Patterns by month, weekday and hour": ("Tendances par mois, jour et heure", "按月份、星期和小时的规律"),
    "Upload transaction exports to see seasonality.": ("Importez les exports de transactions pour voir la saisonnalité.", "上传交易导出文件以查看季节性。"),
    "Strongest month": ("Mois le plus fort", "最强月份"),
    "Softest month": ("Mois le plus faible", "最弱月份"),
    "Best weekday": ("Meilleur jour", "最佳星期"),
    "Biggest daypart": ("Moment de la journée le plus fort", "最大时段"),
    "Year over year": ("D'une année sur l'autre", "同比"),
    "Monthly net sales for each year in the data": ("Ventes nettes mensuelles pour chaque année", "数据中每年的月度净销售额"),
    "Seasonal index": ("Indice saisonnier", "季节指数"),
    "Each month vs the yearly average (100 = typical)": ("Chaque mois par rapport à la moyenne annuelle (100 = normal)", "各月与年平均值对比（100 = 常态）"),
    "When customers come in": ("Quand les clients viennent", "顾客到店时间"),
    "Average net sales per week, by weekday and hour (selected period)":
        ("Ventes nettes moyennes par semaine, par jour et heure (période choisie)", "每周平均净销售额，按星期和小时（所选时间段）"),
    "Daypart mix by month": ("Répartition par moment de la journée et par mois", "按月的时段构成"),
    # reports
    "Upload transaction exports to build reports.": ("Importez les exports de transactions pour créer des rapports.", "上传交易导出文件以生成报表。"),
    "Net sales": ("Ventes nettes", "净销售额"),
    "Processing fees": ("Frais de traitement", "手续费"),
    "Operating expenses": ("Dépenses d'exploitation", "运营支出"),
    "Estimated profit": ("Bénéfice estimé", "预计利润"),
    "Monthly profit & loss": ("Compte de résultat mensuel", "月度损益"),
    "Net sales, costs and estimated profit": ("Ventes nettes, coûts et bénéfice estimé", "净销售额、成本和预计利润"),
    "Monthly P&L table": ("Tableau du compte de résultat mensuel", "月度损益表"),
    "Downloads": ("Téléchargements", "下载"),
    "Exports for your accountant or your records": ("Exports pour votre comptable ou vos archives", "供会计或存档使用的导出文件"),
    "Monthly P&L (CSV)": ("Compte de résultat mensuel (CSV)", "月度损益（CSV）"),
    "Daily summary (CSV)": ("Résumé quotidien (CSV)", "每日汇总（CSV）"),
    "Monthly report": ("Rapport mensuel", "月度报告"),
    "Data quality": ("Qualité des données", "数据质量"),
    "Rejected rows are surfaced here, not silently dropped": ("Les lignes rejetées sont affichées ici, pas ignorées en silence", "被拒绝的行会在此显示，而不是被悄悄丢弃"),
    # settings, team, analyst
    "Personalize how the dashboard looks": ("Personnalisez l'apparence du tableau de bord", "自定义仪表板外观"),
    "Color scheme": ("Jeu de couleurs", "配色方案"),
    "Pick a preset. Changes apply right away across every page.": ("Choisissez un préréglage. Les changements s'appliquent immédiatement.", "选择一个预设。更改会立即应用到所有页面。"),
    "Custom colors": ("Couleurs personnalisées", "自定义颜色"),
    "Start from the current scheme and adjust any color": ("Partez du jeu actuel et ajustez n'importe quelle couleur", "从当前方案开始，调整任意颜色"),
    "Apply custom colors": ("Appliquer les couleurs", "应用自定义颜色"),
    "Reset to default": ("Rétablir par défaut", "恢复默认"),
    "Light sidebar: navigation text switches to dark automatically.": ("Barre latérale claire : le texte de navigation passe automatiquement en foncé.", "浅色侧边栏：导航文字会自动变为深色。"),
    "Keep or share this scheme": ("Conserver ou partager ce jeu", "保留或分享此方案"),
    "Colors are saved for this browser session. To keep them, bookmark the app with this added to the end of its address:":
        ("Les couleurs sont gardées pour cette session. Pour les conserver, ajoutez ceci à la fin de l'adresse et mettez-la "
         "en favori :", "颜色仅在本次浏览器会话中保留。要长期保留，请在网址末尾加上以下内容并收藏："),
    "Preview": ("Aperçu", "预览"),
    "How cards and charts look with the current scheme": ("Apparence des cartes et graphiques avec le jeu actuel", "当前方案下卡片和图表的外观"),
    "Language": ("Langue", "语言"),
    "Team": ("Équipe", "团队"),
    "Role": ("Rôle", "角色"),
    "Remove": ("Retirer", "移除"),
    "Email of someone with an account": ("E-mail d'une personne ayant un compte", "已有账户者的电子邮件"),
    "Add to team": ("Ajouter à l'équipe", "添加到团队"),
    "They need to sign up first. Roles: owner can manage the team and the business; manager can upload data and edit expenses; viewer can only look.":
        ("La personne doit d'abord créer un compte. Rôles : le propriétaire gère l'équipe et l'entreprise ; le gérant "
         "importe des données et modifie les dépenses ; le lecteur consulte seulement.",
         "对方需要先注册。角色：所有者可管理团队和商家；经理可上传数据并编辑支出；查看者只能查看。"),
    "Admin: all accounts": ("Admin : tous les comptes", "管理员：所有账户"),
    "App admins can see every business and manage any team": ("Les administrateurs voient toutes les entreprises et gèrent toutes les équipes", "应用管理员可以查看所有商家并管理任何团队"),
    "Account": ("Compte", "账户"),
    "App role": ("Rôle dans l'application", "应用角色"),
    "Save": ("Enregistrer", "保存"),
    "**Approved functions**": ("**Fonctions approuvées**", "**已批准的函数**"),
    "Which AI model plans the metric calls for your next question": ("Quel modèle d'IA planifie les calculs pour votre prochaine question", "由哪个 AI 模型为您的下一个问题规划指标调用"),
    "Log": ("Journal", "记录"),
}
