"""Privacy policy page for the photos bot (served at /privacy)."""

PRIVACY_HTML = """<!DOCTYPE html>
<html lang="he" dir="rtl">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>מדיניות פרטיות - בוט התמונות של מצילות המזון</title>
<style>
body{font-family:system-ui,-apple-system,"Segoe UI",Arial,sans-serif;max-width:720px;margin:2rem auto;padding:0 1rem;line-height:1.7;color:#222}
h1{font-size:1.6rem}h2{font-size:1.15rem;margin-top:1.8rem}
.en{direction:ltr;text-align:left;border-top:1px solid #ddd;margin-top:2.5rem;padding-top:1rem;color:#444}
</style>
</head>
<body>
<h1>מדיניות פרטיות - בוט התמונות של מצילות המזון</h1>
<p>בוט התמונות הוא כלי פנימי של עמותת מצילות המזון. הוא מקבל בווטסאפ תמונות וסרטונים מפעילות העמותה מצוות, ממתנדבים ומשותפים, ומתייק אותם במאגר התמונות של העמותה.</p>

<h2>איזה מידע נאסף</h2>
<ul>
<li>מספר הטלפון ושם הפרופיל בווטסאפ של מי ששולח לבוט.</li>
<li>התמונות, הסרטונים והקבצים שנשלחים לבוט.</li>
<li>התשובות לשאלות הבוט: תחום הפעילות, האירוע, שם הצלם והאם מופיעים קטינים ויש אישור לצילומם.</li>
</ul>

<h2>למה המידע משמש</h2>
<ul>
<li>תיוק התמונות לפי תחום ואירוע, ושמירת קרדיט לצלם.</li>
<li>שמירה על פרטיות קטינים: תמונות שעשויים להופיע בהן קטינים בלי אישור מסומנות "לא לפרסום" ונשמרות בנפרד עד לאישור מנהל.</li>
<li>שליחת תזכורות ועדכונים לשולח לגבי התמונות ששלח.</li>
</ul>

<h2>איפה המידע נשמר ומי מעבד אותו</h2>
<ul>
<li>התמונות נשמרות בחשבון Google Workspace של העמותה (Google Drive ו-Google Photos), ויומן הפעילות נשמר בגיליון Google Sheets של העמותה.</li>
<li>ההודעות עוברות דרך WhatsApp Business Platform של Meta.</li>
<li>עותקים מוקטנים של התמונות נשלחים לניתוח אוטומטי (זיהוי נושא, איכות וחשד להופעת קטינים) לשירות Claude של Anthropic, דרך ה-API שלו. לפי תנאי השירות של Anthropic למשתמשי API, המידע לא משמש לאימון מודלים.</li>
<li>השרת שמפעיל את הבוט רץ בשירות Render.</li>
</ul>
<p>המידע לא נמכר ולא מועבר לשום גורם אחר. התמונות עצמן משמשות את העמותה לתיעוד ולפרסום פעילותה, ותמונות המסומנות "לא לפרסום" לא מתפרסמות.</p>

<h2>שמירה ומחיקה</h2>
<p>התמונות נשמרות במאגר העמותה כל עוד הן נחוצות לתיעוד ולפרסום הפעילות. אפשר לבקש בכל עת לעיין במידע שנשמר עליכם, לתקן אותו או למחוק אותו, כולל תמונות ששלחתם או תמונות שאתם מופיעים בהן, בפנייה לכתובת <a href="mailto:photos@foodrescuers.org.il">photos@foodrescuers.org.il</a>.</p>

<h2>יצירת קשר</h2>
<p>עמותת מצילות המזון · <a href="mailto:photos@foodrescuers.org.il">photos@foodrescuers.org.il</a></p>
<p>עודכן לאחרונה: דצמבר 2026</p>

<div class="en">
<h2>Privacy Policy - Food Rescuers Photos Bot (English summary)</h2>
<p>The photos bot is an internal tool of the Food Rescuers (מצילות המזון) nonprofit. It receives photos and videos of the organization's activities over WhatsApp and files them in the organization's photo archive.</p>
<p><b>Data collected:</b> the sender's WhatsApp phone number and profile name, the media they send, and their answers to the bot's questions (activity area, event, photographer, and whether minors appear and consent was given).</p>
<p><b>Use:</b> filing photos by area and event with photographer credit, protecting minors' privacy (possibly-restricted photos are held separately until a manager approves), and reminders about the sender's own uploads.</p>
<p><b>Processors:</b> Google Workspace (Drive, Photos, Sheets) of the organization; Meta WhatsApp Business Platform; Anthropic's Claude API for automated analysis of reduced-size copies (API data is not used for model training under Anthropic's terms); Render for hosting. Data is not sold or shared with anyone else.</p>
<p><b>Your rights:</b> to access, correct or delete your data, including photos you sent or appear in, write to <a href="mailto:photos@foodrescuers.org.il">photos@foodrescuers.org.il</a>.</p>
</div>
</body>
</html>
"""
