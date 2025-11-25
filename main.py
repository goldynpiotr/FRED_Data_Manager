import requests as req
import pandas as pd
from fred_key import fred_key
import matplotlib.pyplot as plt
from datetime import datetime
from functools import reduce
from configparser import ConfigParser
import psycopg2
import numpy as np
from dateutil.relativedelta import *

today_date = datetime.today().strftime('%Y-%m-%d')
start_date = '1990-01-01'
api_key = fred_key
url = "https://api.stlouisfed.org/fred/series/observations"
tickers = ['W986RC1Q027SBEA','W791RC1Q027SBEA',"GNP","A127RC1Q027SBEA","W790RC1Q027SBEA","TGDEF","A889RC1Q027SBEA","NETFI"]
#left to right: household savings, household investment, GNP, private domestic business saving, private domestic business investment, gov saving, gov investment, balance on current account (to be inverted)
postgres_config_file = "database.ini"

class Sectoral_Balances():                                      #Class to obtain JSON data from FRED Api & build Pandas Dataframe with all necessary macro data with sectoral balances
    def __init__(self,url, api_key, start_date, today_date, tickers):
        self.url = url
        self.api_key = api_key
        self.today_date = today_date
        self.start_date = start_date
        self.tickers = tickers
        self.df = None

    def __str__(self):
         return "Date: {}, URL: {}, Data Series: {}".format(self.today_date,self.url,self.tickers)

    def download_json(self,ticker):         #Download of FRED series & store it in cleaned Pandas Dataframe

        fred_params = {
        'series_id': ticker,
        'api_key': self.api_key,
        'file_type': 'json',
        'observation_start': self.start_date,
        'observation_end': self.today_date
        }
        get_json  = req.get(self.url,params=fred_params)
        if get_json.status_code == 200:
            data = get_json.json()["observations"]
            data_in_df = pd.DataFrame(data)
            if not data_in_df.empty:
                data_in_df["date"] = pd.to_datetime(data_in_df["date"]).apply(lambda x: x.date())
                data_in_df = data_in_df[data_in_df["date"] > pd.to_datetime(self.start_date).date()]
                data_in_df = data_in_df.reset_index()
                data_in_df.set_index(data_in_df["date"], inplace = True)
                data_in_df["value"] = data_in_df["value"].replace(".","NaN").dropna().astype(float)
                
                data_in_df = data_in_df.drop(columns=['realtime_start','realtime_end', 'date', 'index'], axis=1)
                data_in_df = data_in_df.rename(columns={"value": ticker})
            
                return data_in_df
        else:
            print("Download failed: ",get_json.status_code)
        if data_in_df.empty:
             print("Dataframe is empty, no data to download")

    def adhoc_visualize_data(self, column):         #Ad hoc charting to sense check validity of the data
            plt.plot(self.df[column])
            plt.show()

    def create_sectoral_balances_df(self):          #invokes download_json function and combines all necessary data in main Dataframe. Adds Calculated columns containing sectoral balances data 
        fred_series = []
        for ticker in tickers:
            df = self.download_json(ticker)
            fred_series.append(df)

        self.df = reduce(lambda df1,df2: pd.concat([df1, df2], axis=1), fred_series)
        try:
            self.df["Private Sector Balance: Households&Institutions"] = (self.df["W986RC1Q027SBEA"] - self.df["W791RC1Q027SBEA"])*100/self.df["GNP"]
            self.df["Private Sector Balance: Business"] = (self.df["A127RC1Q027SBEA"] - self.df["W790RC1Q027SBEA"])*100/self.df["GNP"]
            self.df["Public Sector Balance"] = (self.df["TGDEF"] - self.df["A889RC1Q027SBEA"])*100/self.df["GNP"]
            self.df["RoW Balance"] = (-self.df["NETFI"])*100/self.df["GNP"]
            print(self.df.tail(20))
        except Exception as error:
            print("Failed to create sectoral balances columns: ", error)
        return self.df
    
class Postgres_DB_Manager():
    def __init__(self,config_file,section):
        self.config_file = config_file
        self.section = section
        self.conn = None
        self.cursor = None

    def load_config_file(self):     #reads DB config file and returns dictionary with data necessary to connect to DB
        parser = ConfigParser()
        parser.read(self.config_file)
        config = {}
        if parser.has_section(self.section):
            params = parser.items(self.section)
            for key,value in params:
                config[key] = value
        else:
            print("No {} section".format(self.section))
        
        return config

    def connect_to_db(self,config):         #Connects to Database using config file info
        try:
            with psycopg2.connect(**config) as self.conn:
                print("Connected to Postgres server")
                self.cursor = self.conn.cursor()
                return self.conn
        except (psycopg2.DatabaseError, Exception) as error:
            print(error)

    def close_connection(self):             #Closes connnection to DB
        try:
            self.conn.close()
            self.cursor.close()
            print("Connection Closed")
        except Exception as error:
            print("Failed to close connection: ",error)

    def check_db_data(self):                #Check latest data that is stored in DB table
        
        try:
            self.cursor.execute("SELECT CASE WHEN EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name = 'sectoral_balances') THEN 1 ELSE 0 END AS is_it_there")
            if_exists = self.cursor.fetchall()[0][0]
           
            if if_exists == 1:
                print("Table sectoral balances exists")
                self.cursor.execute("SELECT MAX(s.date) FROM Sectoral_Balances s")
                self.conn.commit()
                last_date = self.cursor.fetchall()[0][0]+relativedelta(months=+1)
                last_date_to_str = last_date.isoformat()
            else:
                last_date = '1990-01-01'
                print("Sectoral Balances Table doesn't exist")
        except Exception as error:
            print("Failed to check latest row: ", error)

        print(last_date_to_str)
        return if_exists,last_date_to_str

    def create_balances_table(self):                    #Creates Sectoral Balances table within DB. Method to create custom table to be added
       
        try:
            self.cursor.execute("DROP TABLE IF EXISTS Sectoral_Balances;")
            self.cursor.execute("CREATE TABLE Sectoral_Balances(id SERIAL PRIMARY KEY, Date DATE UNIQUE, Public_Sector REAL, Private_Businesses REAL, Private_Households_Institutions REAL, Rest_of_World REAL);")
            self.conn.commit()
            print("Table created")
        except Exception as error:
            print("Failed to create table", error)

    def input_data_from_df(self,df):                       #Inserts Dataframe data obtained from FRED API to Sectoral Balances table
       
        try:
            for index, row in df.iterrows():
                query = """INSERT INTO Sectoral_Balances (
                    date,
                    public_sector,
                    private_businesses,
                    private_households_institutions,
                    rest_of_world
                    ) VALUES (%s, %s,%s, %s, %s)"""
                self.cursor.execute(query,(index,float(row["Public Sector Balance"]),float(row["Private Sector Balance: Business"]),float(row["Private Sector Balance: Households&Institutions"]),float(row["RoW Balance"])))
            self.conn.commit()
            print("Table populated")
        except Exception as error:
            print("Failed to populate table: ", error)

DB_Connector = Postgres_DB_Manager(postgres_config_file,"postgresql")
parsed_config = DB_Connector.load_config_file()
DB_Connector.connect_to_db(parsed_config)
if_db_exists,last_date_in_db = DB_Connector.check_db_data()
Sectoral_Balance = Sectoral_Balances(url,api_key,last_date_in_db,today_date,tickers)
balances_dataframe = Sectoral_Balance.create_sectoral_balances_df()

if if_db_exists != 1:
    db_sectoral_table = DB_Connector.create_balances_table()

DB_Connector.input_data_from_df(balances_dataframe)
DB_Connector.close_connection()

