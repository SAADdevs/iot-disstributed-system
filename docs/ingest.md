# Ingestion Service

## 1. Overview

The Ingestion Service is responsible for receiving sensor measurements from RabbitMQ, processing the incoming data, and storing it in InfluxDB.

It acts as the bridge between the messaging system and the time-series database.

## 2. Message Reception

The service uses the Pika Python library to communicate with RabbitMQ.

It consumes messages from the `influx_ingest` queue, which receives sensor data published through the `sensors` exchange.

Incoming messages are encoded in JSON format and contain the sensor identifier and environmental measurements.

## 3. Data Processing

After receiving a message, the service:

1. Reads the incoming JSON message.
2. Extracts the sensor identifier and measurement values.
3. Processes the received measurements.
4. Prepares the data for storage in InfluxDB.

The service also uses machine-learning components based on Scikit-learn and serialized models managed with Joblib, where required by the configured processing pipeline.

## 4. Storage in InfluxDB

The processed measurements are stored in InfluxDB, which is designed for time-series data.

The project uses the following bucket:

`Distributed_project`

The stored data includes:

| Field / Tag | Description |
|---|---|
| `sensor_id` | Identifier of the sensor (tag) |
| `temperature` | Air temperature |
| `humidity` | Air humidity |
| `soil_humidity` | Soil moisture |

InfluxDB automatically associates timestamps with the stored measurements, allowing the platform to analyze changes over time.

## 5. Technologies Used

- **Python:** Implements the ingestion logic.
- **Pika:** Receives messages from RabbitMQ.
- **Scikit-learn:** Provides machine-learning functionality.
- **Joblib:** Loads serialized machine-learning models.
- **InfluxDB Client:** Sends measurements to InfluxDB.
- **InfluxDB:** Stores time-series sensor data.
- **Docker:** Runs the ingestion service in an isolated container.

## 6. Configuration

The service uses environment variables to configure its connections and credentials.

These include:

- RabbitMQ connection settings.
- InfluxDB URL and authentication token.
- InfluxDB organization.
- InfluxDB bucket.

The configuration is provided through the project's `.env` file and Docker Compose environment settings.

Sensitive credentials should not be committed to the public repository.

## 7. Execution and Monitoring

The ingestion service starts automatically with the Docker Compose environment.

To inspect its logs:

```bash
docker compose logs -f ingestion
```

The service name in the command should match the name defined in the Docker Compose configuration.

Successful execution can be checked by verifying that incoming messages are processed and that new measurements appear in the `Distributed_project` bucket in InfluxDB.

## 8. Role in the Distributed System

The Ingestion Service connects the messaging layer to the storage layer.

It receives measurements from RabbitMQ, processes them, and stores them in InfluxDB. This makes the collected data available for visualization, monitoring, and further analysis by the platform's other components.
