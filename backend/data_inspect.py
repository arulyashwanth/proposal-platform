import os, json, pandas as pd

BASE = r'D:/3. Internships/ArtiBits/Mekatron_Product/backend/DATA'

summary = {}

for supplier in os.listdir(BASE):
    sup_path = os.path.join(BASE, supplier)
    if not os.path.isdir(sup_path):
        continue
    files = [f for f in os.listdir(sup_path) if os.path.isfile(os.path.join(sup_path, f))]
    sup_info = []
    for f in files:
        ext = os.path.splitext(f)[1].lower()
        file_path = os.path.join(sup_path, f)
        info = {'file': f, 'ext': ext}
        try:
            if ext in ['.xlsx', '.xls']:
                # read first sheet, first few rows
                xl = pd.ExcelFile(file_path)
                sheet = xl.sheet_names[0]
                df = pd.read_excel(xl, sheet_name=sheet, nrows=5)
                info['columns'] = list(df.columns)
                info['sample_rows'] = df.head().to_dict(orient='records')
            elif ext == '.csv':
                df = pd.read_csv(file_path, nrows=5)
                info['columns'] = list(df.columns)
                info['sample_rows'] = df.head().to_dict(orient='records')
            elif ext == '.pdf':
                info['note'] = 'PDF file – needs OCR/parsing manually'
            else:
                info['note'] = 'Unsupported file type'
        except Exception as e:
            info['error'] = str(e)
        sup_info.append(info)
    summary[supplier] = sup_info

# write summary JSON for review
out_path = os.path.join(BASE, 'price_list_summary.json')
with open(out_path, 'w', encoding='utf-8') as f:
    json.dump(summary, f, indent=2, ensure_ascii=False)
print('Summary written to', out_path)
