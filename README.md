# acta24 napi videó

Naponta egyszer (19:00 UTC) lefut, és ha aznap legalább 3 db 7-es vagy afeletti hírértékű cikk jelent meg, elkészíti a függőleges (9:16) videót:
cikk-fotók, animáció, magyar felolvasás (Gemini), komment- és feliratkozás-felhívás. A kész videó a futás Artifacts részében tölthető le, és e-mailt is kapsz róla.

## Beállítás (egyszer kell)
1. GitHub: New repository -> név: `acta24-video` -> **Private** -> Create.
2. Az üres tároló oldalán: "uploading an existing file" -> húzd be a kicsomagolt mappa teljes tartalmát (a `.github` mappát is) -> Commit changes.
3. Settings -> Secrets and variables -> Actions -> New repository secret: név `INGEST_TOKEN`, érték: lásd a chatben.
4. Actions fül -> "Napi TikTok-videó" -> Run workflow (kézi próba). Ha engedélyezést kér, engedélyezd.

## Hogyan működik
- `render.py`: adatok a Supabase `video-adat` függvényből, hang a `hang-gen` függvényből, a videót ffmpeg állítja össze.
- Feltétel, darabszám és szövegek: a Supabase `video-adat` függvényben.
- Időzítés: `.github/workflows/napi-video.yml` (cron sor).
