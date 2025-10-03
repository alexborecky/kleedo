# 🏢 Whisper IVR Business Setup Guide

## **📋 Quick Start: How to Choose Your Business Type**

### **1. 🚀 Start the App**
```bash
python3 app_main.py
```

### **2. 🌐 Open Business Management**
Open your browser and go to:
```
http://localhost:5002/business
```

### **3. 🎯 Choose Your Business Type**
You'll see a web interface where you can:
- **View current business status**
- **Switch between existing businesses**
- **Create a new business**
- **Manage services and slots**

---

## **🔧 How Business Types Work**

### **Available Business Types:**
1. **🦷 Dental Practice** - Clinics, orthodontists, oral surgeons
2. **💇‍♀️ Beauty Salon** - Hair salons, nail salons, beauty treatments
3. **🏥 Medical Practice** - Private clinics, specialists, therapists
4. **💪 Fitness & Wellness** - Personal trainers, yoga studios, massage
5. **👔 Professional Services** - Lawyers, accountants, consultants

### **Each Business Type Includes:**
- ✅ **Pre-configured services** with appropriate durations
- ✅ **Default working hours** typical for that industry
- ✅ **Turnover times** between appointments
- ✅ **Localized names** in Czech and English
- ✅ **Calendar event titles** for Google Calendar

---

## **📱 How to Switch Business Types**

### **Method 1: Web Interface (Recommended)**
1. Go to `http://localhost:5002/business`
2. Select your business from the dropdown
3. Click "Switch to Selected Business"
4. The app now uses your selected business configuration

### **Method 2: Environment Variable**
```bash
export BUSINESS_ID="my_hair_salon"
python3 app_main.py
```

### **Method 3: Create New Business**
1. Go to `http://localhost:5002/business`
2. Fill out the "Create New Business" form
3. Choose your business type
4. The system creates a configuration file automatically

---

## **⚙️ How to Configure Services and Slots**

### **1. Manage Services**
Go to: `http://localhost:5002/business/services`

**What You Can Configure:**
- ✅ **Service names** in Czech and English
- ✅ **Duration** of each service
- ✅ **Calendar titles** for Google Calendar
- ✅ **Add custom services** not in business type defaults

### **2. Configure Slots**
**Business Rules** (configurable per business):
```yaml
business_rules:
  max_advance_booking_days: 60
  max_preferred_days: 3
  slots_per_preferred_day: 2
  max_total_slots_displayed: 6
  slot_consolidation: true
  min_gap_between_slots: 20
```

---

## **👥 How Multiple People Work in Calendar**

### **Staff Configuration**
Each business can have multiple staff members:

```yaml
staff:
  stylists:
    - name: "Anna Nováková"
      specialties: ["haircut", "hair_coloring", "hair_styling"]
      working_days: ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday"]
    
    - name: "Petr Svoboda"
      specialties: ["haircut", "hair_styling", "hair_extensions"]
      working_days: ["monday", "tuesday", "wednesday", "thursday", "friday"]
```

### **How It Works:**
1. **Service Matching**: System finds staff who can perform requested services
2. **Availability Checking**: Only shows slots when staff are working
3. **Specialty Filtering**: Customers get appointments with qualified staff
4. **Working Day Support**: Different staff can work different days

---

## **📁 File Structure**

```
whisper-ivr/
├── config/
│   ├── business_types.yml          # Business type templates
│   ├── active_business.txt         # Currently active business
│   ├── hair_salon_example.yml     # Example hair salon config
│   └── your_business.yml          # Your business config
├── modules/
│   ├── business_config.py          # Configuration manager
│   ├── business_setup.py           # Setup wizard
│   └── business_management.py      # Web interface
└── app_main.py                     # Main application
```

---

## **🎯 Step-by-Step Setup Example**

### **Setting Up a Hair Salon:**

1. **Start the app:**
   ```bash
   python3 app_main.py
   ```

2. **Open business management:**
   ```
   http://localhost:5002/business
   ```

3. **Create new business:**
   - Business ID: `my_hair_salon`
   - Business Name: `My Hair Studio`
   - Business Type: `beauty`
   - Phone: `+420123456789`
   - Email: `info@myhairstudio.cz`

4. **Switch to your business:**
   - Select `my_hair_salon` from dropdown
   - Click "Switch to Selected Business"

5. **Manage services:**
   - Go to `http://localhost:5002/business/services`
   - Add custom services like "Hair Extensions"
   - Configure durations and names

6. **Your app now runs as a hair salon!**

---

## **🔍 Current Active Business**

### **Check Active Business:**
- Go to `http://localhost:5002/business`
- Look at the "Current Business Status" card
- Shows which business is currently active

### **Default Business:**
- If no business is selected, uses `BUSINESS_ID = "default"`
- Falls back to dental practice configuration
- **This is why you need to explicitly choose your business type!**

---

## **🚨 Common Issues & Solutions**

### **Problem: App still shows dental services**
**Solution:** You haven't switched to your business yet
1. Go to `http://localhost:5002/business`
2. Select your business from dropdown
3. Click "Switch to Selected Business"

### **Problem: Can't find business management page**
**Solution:** Make sure you're running the updated `app_main.py`
1. Stop the old app
2. Run `python3 app_main.py`
3. Go to `http://localhost:5002/business`

### **Problem: Services not showing correctly**
**Solution:** Check your business configuration
1. Verify `config/active_business.txt` contains your business ID
2. Check your business YAML file exists
3. Restart the app after configuration changes

---

## **📞 Support**

### **Need Help?**
1. **Check the web interface** at `/business` for current status
2. **Verify configuration files** in the `config/` directory
3. **Check app logs** for error messages
4. **Restart the app** after configuration changes

### **Business Types Not Working?**
- Make sure `config/business_types.yml` exists
- Verify your business configuration file is valid YAML
- Check that `BUSINESS_ID` environment variable is set correctly

---

## **🎉 You're Ready!**

Once you've:
1. ✅ **Created your business configuration**
2. ✅ **Switched to your business**
3. ✅ **Configured your services**

Your Whisper IVR app will automatically:
- 🎯 **Use your business type** (hair salon, dental, etc.)
- ⏰ **Show appropriate service durations**
- 🌍 **Display localized names** in Czech/English
- 📅 **Create calendar events** with your business branding
- 👥 **Handle multiple staff** and specialties
- ⚙️ **Apply your business rules** for slot management

**The app is now completely customized for your business type!** 🚀
