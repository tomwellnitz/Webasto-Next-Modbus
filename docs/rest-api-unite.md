# Ampure / Webasto Unite REST configuration fields

The Unite serves its whole configuration from one endpoint, `GET /api/configuration-fields/`. This page lists the 133 fields that one Unite returned. The firmware version was not recorded: the endpoint does not report it. Other firmware versions can return other fields. Field metadata such as `readOnly` comes from the wallbox; a field without `readOnly` is probably writable, but that is not confirmed.

The integration reads these fields (tracked in [#97](https://github.com/tomwellnitz/Webasto-Next-Modbus/issues/97)):

- Controls: `ocppConfigurations.freeModeActive`, `ocppConfigurations.freeModeRfid`, `generalSettings.ledDimmingLevel` and `generalSettings.randomisedDelayMaximumDuration`.
- Settings written by Home Assistant: `installationSettings.lockableCable` (*Cable locking*), `authorizationMode.mode` (*Authorization mode* select), `generalSettings.ecoCharge` (*Off-peak charging*, `1`/`0`), `ocppConfigurations.continueChargingAfterPowerLoss` (`True`/`False`) and `wifiHotspotSettings.enable` (*Wi-Fi hotspot*, `true`/`false`). Each value is written in the form the wallbox reports it. `RestClient.set_unite_setting` refuses every other field (`UNITE_WRITABLE_FIELDS`), so network fields and secrets cannot be written.
- Settings shown read-only: `installationSettings.operationMode`, `currentLimiterValue`, `loadSheddingMinimumCurrent`, `unbalancedLoadDetection`, `unbalancedLoadDetectionMaxCurrent`, `generalSettings.ecoChargeWeekends` and `dlmSettings.dlmMode`. The *Authorization mode* sensor also shows `authorizationMode.mode`. The installer settings stay read-only, so that a typo or an automation cannot raise the installation current limit. Leaving Modbus TCP in `dlmMode` can stop the Modbus control.
- The integration does not read `generalSettings.ecoChargeInterval`: on firmware 3.187 it stays `-` after you set a period.

It keeps no other field, so the passwords and keys in the response never reach entities or diagnostics.

## Endpoints

On this Unite, `/api/configuration-fields/` returned the fields. `/api/configuration-structure`, `/api/sections/*`, `/api/dashboard-information` and `/api/current-errors` returned `404`.

Each field has `fieldKey`, `fieldLabel`, `description`, `category` (always `basic-field`), `validation`, `value`, and optionally `readOnly` and `valueDescription` (the allowed values with a label). Boolean OCPP settings use the strings `"TRUE"` / `"FALSE"`. Other switches use `"true"` / `"false"`, or the numbers `0` / `1`.

## Notes for the integration

- **`authorizationMode.mode`** decides who can start a session: `localList` (RFID cards on the wallbox's list), `acceptAll` (any RFID card), `autoStart` (every vehicle, without a card) or `ocppList` (the OCPP backend decides). With `acceptAll` or `autoStart`, turning free charging off does not stop other people from charging. The *Authorization mode* sensor shows it.
- **Off-peak charging** is `installationSettings.operationMode` (`1` Normal, `2` Peak / Off-Peak, `3` TIC) with `generalSettings.ecoCharge`, `ecoChargeInterval`, `ecoChargeWeekends` and `continueChargingEndPeakInterval`. The description of `ecoCharge` says it can only be used when `authorizationMode.mode` is `ocppList`.
- **Installation limits**: `installationSettings.currentLimiterValue` (6 to 32 A), `currentLimiterPhase`, `loadSheddingMinimumCurrent`, `unbalancedLoadDetection` and `unbalancedLoadDetectionMaxCurrent`.
- **Wi-Fi hotspot**: `wifiHotspotSettings.enable` and `timeout` (`Disabled` or 5 to 30). With `ocppConfigurations.dailyReboot`, the hotspot timeout probably starts again every day. Not verified.
- **Phase switching**: `ocppConfigurations.connectorSwitch3To1PhaseSupported` is read-only and was `FALSE`. That is the OCPP view; the Modbus phase register 405 is a separate interface.
- **Secrets in the response**: the endpoint returns Wi-Fi, hotspot and APN passwords, the OCPP `authorizationKey`, the RFID `localList` and network addresses in plain text. Never log the response or put it in diagnostics without redaction.

## Fields

### `wifiSettings`

| Field key | Read-only | Options | Description |
| :--- | :--- | :--- | :--- |
| `ipSetting` | | `Static`, `DHCP` | used for setting the ipSetting |
| `gateway` | | | used for setting gateway, this setting can only be used if wifiSettings.ipAddress is Static |
| `ipAddress` | | | used for setting ipAddress, this setting can only be used if wifiSettings.ipAddress is Static |
| `primaryDns` | | | used for setting primaryDns, this setting can only be used if wifiSettings.ipAddress is Static |
| `networkMask` | | | used for setting networkMask, this setting can only be used if wifiSettings.ipAddress is Static |
| `enable` | | `false` (Disabled), `true` (Enabled) | used for enabling/disabling wifi interface. This setting can only be used if cellularSettings.enable is false |
| `ssid` | | | used for setting ssid |
| `password` | | | used for setting wifi password |
| `priority` | | | used for setting priority of wifi interface to access the Internet |
| `secondaryDns` | | | used for setting secondaryDns, this setting can only be used if wifiSettings.ipAddress is Static |
| `securityType` | | `none` (None), `WPA` (WPA/WPA2 PSK) | used for setting wifi securityType as None or WPA |

### `ocppConfigurations`

| Field key | Read-only | Options | Description |
| :--- | :--- | :--- | :--- |
| `authorizeRemoteTxRequests` | | | used for setting authorizeRemoteTxRequests |
| `chargingScheduleMaxPeriods` | yes | | shows the chargingScheduleMaxPeriods |
| `meterValuesSampledData` | | | used for setting meterValuesSampledData |
| `resetRetries` | | | used for setting resetRetries |
| `freeModeRfid` | | | used for setting freeModeRFID |
| `maxTimeChargeComplete` | | | used for setting maxTimeChargeComplete |
| `maxChargingProfilesInstalled` | yes | | shows the maxChargingProfilesInstalled |
| `lightIntensity` | | | used for setting lightIntensity |
| `localAuthorizeOffline` | | | used for setting localAuthorizeOffline |
| `authorizationKey` | | | used for setting authorizationKey |
| `meterValuesAlignedDataMaxLength` | yes | | shows the meterValuesAlignedDataMaxLength |
| `authorizationCacheEnabled` | | | used for setting authorizationCacheEnabled |
| `localAuthListMaxLength` | | | used for setting localAuthListMaxLength |
| `unlockConnectorOnEvSideDisconnect` | | | used for setting unlockConnectorOnEvSideDisconnect |
| `clockAlignedDataInterval` | | | used for setting clockAlignedDataInterval |
| `stopTxnSampledDataMaxLength` | yes | | shows the stopTxnSampledDataMaxLength |
| `installationErrorEnable` | | | used for setting installationErrorEnable |
| `chargeProfileMaxStackLevel` | yes | | shows the chargeProfileMaxStackLevel |
| `continueChargingAfterPowerLoss` | | | used for setting continueChargingAfterPowerLoss |
| `freeModeActive` | | | used for setting freeModeActive |
| `allowOfflineTxForUnknownId` | | | used for setting allowOfflineTxForUnknownId |
| `connectorSwitch3To1PhaseSupported` | yes | | shows the connectorSwitch3To1PhaseSupported |
| `websocketPingInterval` | | | used for setting websocketPingInterval |
| `connectorPhaseRotationMaxLength` | yes | | shows the connectorPhaseRotationMaxLength |
| `sendTotalPowerValue` | | | used for setting sendTotalPowerValue |
| `chargingScheduleAllowedChargingRateUnit` | yes | | shows the chargingScheduleAllowedChargingRateUnit |
| `localAuthListEnabled` | | | used for setting localAuthListEnabled |
| `stopTransactionOnEvSideDisconnect` | | | used for setting stopTransactionOnEvSideDisconnect |
| `connectionTimeOut` | | | used for setting connectionTimeOut |
| `stopTxnAlignedData` | yes | | shows the stopTxnAlignedData |
| `dailyReboot` | | | used for setting dailyReboot |
| `rfidEndianness` | | | used for setting rfidEndianness |
| `meterValueSampleInterval` | | | used for setting meterValueSampleInterval |
| `connectorPhaseRotation` | yes | | shows the connectorPhaseRotation |
| `minimumStatusDuration` | | | used for setting minimumStatusDuration |
| `meterValuesSampledDataMaxLength` | yes | | shows the meterValuesSampledDataMaxLength |
| `maxPowerChargeComplete` | | | used for setting maxPowerChargeComplete |
| `stopTxnAlignedDataMaxLength` | yes | | shows the stopTxnAlignedDataMaxLength |
| `stopTransactionOnInvalidId` | | | used for setting stopTransactionOnInvalidId |
| `heartbeatInterval` | | | used for setting heartbeatInterval |
| `numberOfConnectors` | yes | | shows the numberOfConnectors |
| `localPreAuthorize` | | | used for setting localPreAuthorize |
| `blinkRepeat` | | | used for setting blinkRepeat |
| `transactionMessageAttempts` | | | used for setting transactionMessageAttempts |
| `transactionMessageRetryInterval` | | | used for setting transactionMessageRetryInterval |
| `reserveConnectorZeroSupported` | yes | | shows the reserveConnectorZeroSupported |
| `stopTxnSampledData` | | | used for setting stopTxnSampledData |
| `sendLocalListMaxLength` | | | used for setting sendLocalListMaxLength |
| `getConfigurationMaxKeys` | yes | | shows the getConfigurationMaxKeys |
| `supportedFeatureProfiles` | yes | | shows the supportedFeatureProfiles |
| `meterValuesAlignedData` | | | used for setting meterValuesAlignedData |
| `bootNotificationAfterConnectionLoss` | | | used for setting bootNotificationAfterConnectionLoss |
| `maxEnergyOnInvalidId` | | | used for setting maxEnergyOnInvalidId |
| `supportedFeatureProfilesMaxLength` | yes | | shows the supportedFeatureProfilesMaxLength |

### `wifiHotspotSettings`

| Field key | Read-only | Options | Description |
| :--- | :--- | :--- | :--- |
| `ipRangeEnd` | | | used for setting ipRangeEnd of wifi hotspot ip address |
| `enable` | | `false` (Disabled), `true` (Enabled) | used for enabling/disabling wifi hotspot |
| `timeout` | | `Disabled`, `5`, `10`, `15`, `20`, `25`, `30` | used for setting wifi hotspot timeout |
| `ipRangeStart` | | | used for setting ipRangeStart of wifi hotspot ip address |
| `password` | | | used for setting wifi hotspot password |
| `ipAddress` | | | used for setting ipAddress of wifi hotspot |
| `ssid` | | | used for setting wifi hotspot ssid |

### `ethernetSettings`

| Field key | Read-only | Options | Description |
| :--- | :--- | :--- | :--- |
| `dhcpRangeEnd` | | | used for setting dhcpRangeEnd, this setting can only be used if ethernetSettings.ipSetting is DHCP Server |
| `dhcpRangeStart` | | | used for setting dhcpRangeStart, this setting can only be used if ethernetSettings.ipSetting is DHCP Server |
| `ipSetting` | | `Static`, `DHCPServer` (DHCP Server), `DHCP` (DHCP Client) | used for setting ipSetting |
| `gateway` | | | used for setting gateway, this setting can only be used if ethernetSettings.ipSetting is either Static or DHCP Server |
| `ipAddress` | | | used for setting ipAddress, this setting can only be used if ethernetSettings.ipSetting is either Static or DHCP Server |
| `primaryDns` | | | used for setting primaryDns, this setting can only be used if ethernetSettings.ipSetting is either Static or DHCP Server |
| `dipSwitchIpAddress` | | | used for setting dipSwitchIpAddress |
| `enable` | yes | | used for showing ethernetSettings interface |
| `networkMask` | | | used for setting newtorkMask, this setting can only be used if ethernetSettings.ipSetting is either Static or DHCP Server |
| `priority` | | | used for setting priority of ethernet interface to access the Internet |
| `secondaryDns` | | | used for setting secondaryDns, this setting can only be used if ethernetSettings.ipSetting is either Static or DHCP Server |

### `dlmSettings`

| Field key | Read-only | Options | Description |
| :--- | :--- | :--- | :--- |
| `fifoPercentage` | | `10`, `20`, `30`, `40`, `50`, `60`, `70`, `80`, `90` | used for setting fifoPercentage, this setting can only be used if dlmSettings.loadManagementMode is combined |
| `mainCircuitCurrent` | | | used for setting mainCircuitCurrent, the value should be greater than dlmSettings.totalCurrentLimit |
| `dlmMode` | | `Enabled` (Master/Slave Mode), `Modbus` (Modbus TCP), `Disabled` | used for choosing dlmMode |
| `cpRole` | | `Slave` (Slave Mode), `Master` (Master Mode) | used for setting cpRole, this setting can only be used if dlmSettings.dlmMode is Master/Slave |
| `supplyType` | | `Static`, `MID`, `TIC` | used for setting supplyType of dlm system |
| `loadManagementMode` | | `EquallyShared` (Equally Shared), `FIFO` (First-In-First-Out), `Combined` | used for setting how the current is shared in the dlm system |
| `totalCurrentLimit` | | | used for setting totalCurrentLimit for dlm system, dlmSettings.totalCurrentLimit must be less than (dlmSettings.mainCircuitCurrent) or more than half of (dlmSettings.mainCircuitCurrent) |

### `ocppSettings`

| Field key | Read-only | Options | Description |
| :--- | :--- | :--- | :--- |
| `centralSystemAddress` | | | used for setting centralSystemAddress |
| `ocppVersion` | | | used for choosing ocppVersion |
| `chargePointId` | | | used for setting chargePointId |

### `cellularSettings`

| Field key | Read-only | Options | Description |
| :--- | :--- | :--- | :--- |
| `simPin` | | | used for setting simPin |
| `enable` | | `false` (Disabled), `true` (Enabled) | used for enabling/disabling cellular interface. This setting can only be used if wifiSettings.enable is false |
| `apnPassword` | | | used for setting apnPassword |
| `apnName` | | | used for setting apnName |
| `priority` | | | used for setting priority of cellular interface to access the Internet |
| `apnUsername` | | | used for setting apnUsername |

### `generalSettings`

| Field key | Read-only | Options | Description |
| :--- | :--- | :--- | :--- |
| `displayLanguage` | | `en` (English), `tr` (Türkçe), `fr` (Français), `de` (Deutsch), `it` (Italiano), `ro` (Română), `es` (Español), `fi` (Suomi), `cz` (Čeština), `da` (Dansk), `he` (עב'ת), `hu` (Magyar), `nl` (Nederlands), `no` (Norsk), `pl` (Polski), `sk` (Slovák), `sv` (Svenska), `bg` (български), `gr` (Ελληνικά), `me` (црногорски), `ba` (босански), `rs` (Srpski Jezik), `hr` (Hrvatski) | used for setting language of wallbox display |
| `backlightDimmingLvl` | | `veryLow` (Very Low), `low` (Low), `mid` (Mid), `high` (High), `timeBased` (Time Based), `userInteraction` (User Interaction) | used for setting backlightDimmingLvl of wallbox |
| `continueChargingEndPeakInterval` | | `0` (Disabled), `1` (Enabled) | used for enabling/disabling continueChargingEndPeakInterval |
| `timeZone` | | 410 IANA time zone names, for example `Europe/Berlin` | used for setting timeZone |
| `backlightDimmingSunrise` | | | used for setting backlightDimmingSunrise,this setting can only be used if generalSettings.backlightDimmingLvl is time based |
| `ecoChargeWeekends` | | `0` (Disabled), `1` (Enabled) | used for enabling/disabling ecoChargeWeekends |
| `standbyLedBehaviour` | | `0` (Off), `1` (On) | used for setting standbyLedBehaviour |
| `ledDimmingLevel` | | `veryLow` (Very Low), `low` (Low), `mid` (Mid), `high` (High), `timeBased` (Time Based) | used for setting ledDimmingLevel of wallbox |
| `ledDimmingSunrise` | | | used for setting ledDimmingSunrise, this setting can only be used if generalSettings.ledDimmingLevel is time based |
| `continueChargingWithoutReauthAfterPowerLoss` | | `0` (Disabled), `1` (Enabled) | used for enabling/disabling continueChargingWithoutReauthAfterPowerLoss |
| `qrCode` | | `0` (Disabled), `1` (Enabled) | used for enabling/disabling qrCode |
| `ecoCharge` | | `0` (Disabled), `1` (Enabled) | used for setting ecoCharge, this setting can only be use if authorizationMode.mode is ocppList |
| `webconfigLanguage` | | `en` (English), `tr` (Türkçe), `fr` (Français), `de` (Deutsch), `it` (Italiano), `ro` (Română), `es` (Español), `fi` (Suomi), `cz` (Čeština), `da` (Dansk), `he` (עב'ת), `hu` (Magyar), `nl` (Nederlands), `no` (Norsk), `pl` (Polski), `sk` (Slovák), `sv` (Svenska) | used for setting webconfig language |
| `uiTheme` | | `darkblue` (Dark Blue), `orange` (Orange) | used for changing theme of wallbox |
| `randomisedDelayMaximumDuration` | | `0` (Disabled), `1-1800` (Randomised Delay Maximum Duration is enabled) | used for setting randomisedDelayMaximumDuration |
| `contactInfo` | | | used for setting contactInfo if you want to delete this info, you can set the contact info value as a whitespace string |
| `backlightDimmingSunset` | | | used for setting backlightDimmingSunset, this setting can only be used if generalSettings.backlightDimmingLvl is time based |
| `ecoChargeInterval` | | | used for setting ecoChargeInterval |
| `ledDimmingSunset` | | | used for setting ledDimmingSunset, this setting can only be used if generalSettings.ledDimmingLevel is time based |
| `showServiceContactInfoOnHmi` | | `0` (Disabled), `1` (Enabled) | used for enabling/disabling showServiceContactInfoOnHmi |

### `authorizationMode`

| Field key | Read-only | Options | Description |
| :--- | :--- | :--- | :--- |
| `localList` | | | used for setting authorization mode as localList, rfid uids should be in a comma separated string |
| `mode` | | `localList` (RFID Local List), `acceptAll` (Accept All RFID's), `autoStart` (Autostart), `ocppList` (Ocpp Enabled) | used for setting authorizationMode of wallbox |

### `installationSettings`

| Field key | Read-only | Options | Description |
| :--- | :--- | :--- | :--- |
| `location` | | `0` (Disabled), `1` (Enabled) | used for setting location |
| `powerOptimizerExternalMeter` | | `0` (Auto Selected), `1` (Klefr 6924/6934), `2` (Garo GNM3T/GNM3D), `3` (Embedded Power Optimizer with CT), `4` (P1 Slimmemeter) | used for setting powerOptimizerExternalMeter, this setting can only be used if installationSettings.operationMode is either 'Normal' or 'Peak / Off-Peak' |
| `powerOptimizer` | | `0` (Disabled), `10-100` (Power optimizer is enabled) | used for setting powerOptimizer, this setting can only be used if installationSettings.operationMode is either 'Normal' or 'Peak / Off-Peak' |
| `externalEnableInput` | | `0` (Disabled), `1` (Enabled) | used for setting externalEnableInput |
| `lockableCable` | | `0` (Disabled), `1` (Enabled) | used for setting lockableCable |
| `loadSheddingMinimumCurrent` | | | used for setting loadSheddingMinimumCurrent, this setting can only be used if installationSettings.loadSheddingMinimumCurrent is between 0 and installationSettings.currentLimiterValue |
| `unbalancedLoadDetection` | | `0` (Disabled), `1` (Enabled) | used for setting unbalancedLoadDetection |
| `earthingType` | | `0` (TN/TT), `1` (IT/SplitPhase) | used for setting earthingType |
| `unbalancedLoadDetectionMaxCurrent` | | | used for setting unbalancedLoadDetectionMaxCurrent. If installationSettings.unbalancedLoadDetection is enable, the installationSettings.unbalancedLoadDetectionMaxCurrent should be between 6 and installationSettings.currentLimiterValue |
| `currentLimiterPhase` | | `0` (One Phase), `1` (Three Phase) | used for setting currentLimiterPhase |
| `currentLimiterValue` | | | used for setting currentLimiterValue, currentLimiterValue should be between 6 and 32 |
| `operationMode` | | `1` (Normal), `2` (Peak / Off-Peak), `3` (TIC) | used for setting operationMode |
