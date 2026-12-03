# Vimtag / MIPC Camera per Home Assistant

Integrazione **locale** per le telecamere **Vimtag** (e altre basate sulla piattaforma **MIPC**) che non offrono né RTSP né ONVIF: video dal vivo, movimento, suono, brandeggio e impostazioni direttamente in Home Assistant, **senza cloud**.

> *English: local Home Assistant integration for Vimtag / MIPC cameras without RTSP or ONVIF: live video, motion and sound detection, pan/tilt and settings, no cloud needed. Cameras on your network are found automatically.*

## Cosa fa

- 🔎 **Trova da sola le telecamere** nella rete di Home Assistant: scegli quella da aggiungere e inserisci solo la password.
- 🎥 **Video dal vivo** H.264 con audio (streaming RTMP aperto su richiesta, mostrato da Home Assistant in HLS) e foto istantanee.
- 🏃 **Movimento** e 🔊 **Suono** in tempo reale, dagli eventi della telecamera.
- ↔️ **Brandeggio**: pulsanti Su / Giù / Sinistra / Destra.
- ⚙️ **Impostazioni**: sensibilità movimento giorno/notte, sensibilità suono, allarme, modalità giorno/notte, luminosità, contrasto, saturazione, volume altoparlante, livello microfono, immagine capovolta, data e ora sull'immagine, riavvio.
- 📊 **Diagnostica**: qualità Wi-Fi, ultimo avvio, stato scheda SD, firmware.
- 🔒 **Tutto in locale**: puoi bloccare l'accesso a internet della telecamera nel router e continua a funzionare.

Ogni telecamera è un dispositivo separato: puoi aggiungerne quante vuoi.

## Telecamere compatibili

Telecamere la cui pagina web (`http://IP-della-telecamera/`) è l'interfaccia **"mipc"** con accesso tramite *ID dispositivo* e password.

| Modello | Firmware | Stato |
|---|---|---|
| Vimtag CP3 | v5.1.10.1812141605 | ✅ provata |

Hai provato un altro modello? Apri una segnalazione con modello e firmware.

## Installazione (HACS)

1. HACS → menu ⋮ → **Repository personalizzati** → aggiungi `https://github.com/Elleukappa/vimtag-mipc`, categoria **Integrazione**.
2. Cerca **Vimtag / MIPC Camera** e installa.
3. Riavvia Home Assistant.

Installazione manuale: copia `custom_components/vimtag_mipc` nella cartella `config/custom_components/` e riavvia.

## Aggiungere una telecamera

**Impostazioni → Dispositivi e servizi → Aggiungi integrazione → Vimtag / MIPC Camera.**

- L'integrazione cerca le telecamere nella rete di Home Assistant e mostra quelle non ancora configurate: scegline una, dalle un nome e inserisci la **password della sua pagina web**.
- Se non viene trovata (per esempio è in un'altra rete), scegli **Inserisci un indirizzo a mano** e scrivi indirizzo IP e password: l'ID dispositivo viene letto in automatico.
- Se la telecamera cambia indirizzo IP: menu ⋮ della voce → **Riconfigura**. Consiglio: riserva un indirizzo fisso a ogni telecamera nel router (DHCP).
- Se cambi la password della telecamera, Home Assistant te la richiede da solo.

**Opzioni** (pulsante *Configura*): fotogrammi al secondo della vista a immagini e per quanti secondi *Movimento*/*Suono* restano accesi dopo l'evento.

## Movimento e suono

- La telecamera rileva movimento e suono **solo con l'interruttore _Allarme_ acceso**: lascialo acceso.
- **Sensibilità suono**: con un valore maggiore di 0 l'integrazione aggiunge il suono alle sorgenti dell'allarme della telecamera; con 0 lo toglie e il sensore *Suono* non scatta più.
- La telecamera manda lo stesso avviso per movimento e rumore: l'integrazione considera **suono** un avviso che arriva senza movimento in corso. Un rumore durante un movimento viene quindi contato come movimento.
- Ogni evento genera anche l'evento Home Assistant `vimtag_mipc_event` (con `device_id`, `type`, `code`, `motion`, `alert`, `source`), utile nelle automazioni.

## Limiti

- **Audio bidirezionale non disponibile**: il canale "parla" della telecamera usa un protocollo proprietario non documentato.
- Il video passa da RTMP a HLS: qualche secondo di ritardo. WebRTC (go2rtc) con queste telecamere non funziona e Home Assistant ripiega da solo su HLS.

## Servizio diagnostico

`vimtag_mipc.request` (solo amministratori) invia un comando grezzo alla telecamera usando la sessione già aperta e restituisce la risposta, per esempio:

```yaml
action: vimtag_mipc.request
data:
  msg_type: ccm_alert_action_get
```

## Come funziona

Il protocollo è stato ricostruito dal JavaScript della pagina web della telecamera: scambio di chiavi Diffie-Hellman, password cifrata (DES su MD5), richieste firmate, coda messaggi per gli eventi. La password resta salvata solo in Home Assistant e non viaggia in chiaro, ma la protezione del protocollo è debole (DES, connessione HTTP): tieni le telecamere in una rete fidata.

Progetto indipendente, non collegato a Vimtag.

## Licenza

MIT
