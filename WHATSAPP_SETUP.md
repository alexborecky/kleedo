# 📱 WhatsApp Integration Setup Guide

## 🚀 Quick Start

Your Medik IVR system now supports **WhatsApp integration** alongside voice calls! Users can book appointments, cancel, and reschedule via WhatsApp messages.

## ⚙️ Environment Variables

Add these to your `.env` file:

```bash
# WhatsApp Configuration
ENABLE_WHATSAPP=true
WHATSAPP_FROM_NUMBER=+1415XXXXXXX  # Your Twilio WhatsApp number
WHATSAPP_WEBHOOK_SECRET=your_secret_here  # Optional webhook security
```

## 🔧 Twilio Configuration

### 1. Enable WhatsApp in Twilio Console
1. Go to [Twilio Console](https://console.twilio.com/)
2. Navigate to **Messaging** → **Try it out** → **Send a WhatsApp message**
3. Click **"Set up WhatsApp sandbox"**
4. You'll get a **WhatsApp number** (usually +1 415 XXX XXXX)

### 2. Configure Webhook
1. In Twilio Console, go to **Messaging** → **Settings** → **Messaging Service**
2. Create a new messaging service or edit existing
3. Set **Inbound webhook URL** to: `https://your-domain.com/webhook/whatsapp`
4. Set **HTTP method** to: `POST`

### 3. Test WhatsApp
1. Send the **join code** from Twilio to your WhatsApp number
2. You'll get a confirmation message
3. Now you can send/receive WhatsApp messages!

## 🎯 Features

### ✅ What Works
- **Appointment booking** via WhatsApp
- **Cancellation/rescheduling** via WhatsApp
- **Multi-language support** (Czech/English auto-detection)
- **Same business logic** as voice calls
- **SMS confirmation** (if enabled)
- **Persistent chat sessions**

### 📱 User Experience
1. **User sends message** → AI detects intent
2. **AI offers slots** → User selects time
3. **AI confirms booking** → Sends SMS confirmation
4. **Session cleanup** → Ready for next user

## 🧪 Testing

### Test Endpoint
Check `/test` endpoint to verify WhatsApp configuration:
```json
{
  "whatsapp_enabled": true,
  "whatsapp_from": "+1415XXXXXXX",
  "messaging_enabled": true
}
```

### Test Flow
1. Send "Dobrý den" to your WhatsApp number
2. AI responds with service options
3. Say "preventivní prohlídku" (prevention checkup)
4. AI offers available slots
5. Select a time (e.g., "9:00")
6. AI confirms and sends SMS

## 🔒 Security

- **Webhook validation** - Only accepts messages from Twilio
- **Session isolation** - Each WhatsApp number has separate state
- **Rate limiting** - Built-in protection against spam
- **Environment control** - Can disable via `ENABLE_WHATSAPP=false`

## 🚨 Troubleshooting

### Common Issues
1. **"WhatsApp disabled"** → Check `ENABLE_WHATSAPP=true` in `.env`
2. **"No webhook received"** → Verify Twilio webhook URL
3. **"Failed to send response"** → Check Twilio credentials
4. **"No phone number found"** → Verify WhatsApp number format

### Debug Logs
Look for these log messages:
- `📱 WhatsApp message from +1234567890: Hello`
- `🆕 New WhatsApp session: whatsapp_+1234567890_1234567890`
- `📤 WhatsApp response sent: Dobrý den! Jak vám mohu pomoci?`

## 🎉 What's Next?

Your system now has **omnichannel capabilities**:
- ✅ **Voice calls** - Traditional phone booking
- ✅ **WhatsApp** - Modern messaging booking
- 🔄 **Web interface** - Future enhancement
- 🔄 **Mobile app** - Future enhancement

**Competitive advantage achieved!** 🚀
