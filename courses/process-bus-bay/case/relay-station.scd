<?xml version="1.0" encoding="UTF-8"?>
<!-- Synthetic station file for the course case: the version the relay was loaded with. No real names. -->
<SCL xmlns="http://www.iec.ch/61850/2003/SCL" version="2007" revision="B" release="4">
  <Header id="Training bay" version="1" revision="3" toolID="test"/>
  <Communication>
    <SubNetwork name="PB" type="8-MMS">
      <ConnectedAP iedName="MU1" apName="P1">
        <Address><P type="IP">192.168.10.10</P><P type="IP-SUBNET">255.255.255.0</P></Address>
        <GSE ldInst="CTRL" cbName="GoCB1"><Address><P type="MAC-Address">01-0C-CD-01-00-10</P><P type="APPID">0010</P><P type="VLAN-ID">00A</P><P type="VLAN-PRIORITY">4</P></Address>
          <MinTime unit="s" multiplier="m">4</MinTime><MaxTime unit="s" multiplier="m">1000</MaxTime></GSE>
        <SMV ldInst="MU" cbName="MSVCB01"><Address><P type="MAC-Address">01-0C-CD-04-00-01</P><P type="APPID">4001</P><P type="VLAN-ID">014</P><P type="VLAN-PRIORITY">4</P></Address></SMV>
      </ConnectedAP>
      <ConnectedAP iedName="REL1" apName="P1">
        <Address><P type="IP">192.168.10.20</P><P type="IP-SUBNET">255.255.255.0</P></Address>
        <GSE ldInst="PROT" cbName="GoCB1"><Address><P type="MAC-Address">01-0C-CD-01-00-11</P><P type="APPID">0011</P><P type="VLAN-ID">00A</P><P type="VLAN-PRIORITY">4</P></Address>
          <MinTime unit="s" multiplier="m">4</MinTime><MaxTime unit="s" multiplier="m">1000</MaxTime></GSE>
      </ConnectedAP>
    </SubNetwork>
  </Communication>
  <IED name="MU1" type="6MU85" manufacturer="SIEMENS" configVersion="V10">
    <AccessPoint name="P1"><Server>
      <LDevice inst="MU">
        <LN0 lnClass="LLN0" inst="" lnType="LLN0_t">
          <DataSet name="PhsMeas1">
            <FCDA ldInst="MU" prefix="I01A" lnClass="TCTR" lnInst="1" doName="AmpSv" daName="instMag.i" fc="MX"/>
            <FCDA ldInst="MU" prefix="I01A" lnClass="TCTR" lnInst="1" doName="AmpSv" daName="q" fc="MX"/>
            <FCDA ldInst="MU" prefix="I01B" lnClass="TCTR" lnInst="2" doName="AmpSv" daName="instMag.i" fc="MX"/>
            <FCDA ldInst="MU" prefix="I01B" lnClass="TCTR" lnInst="2" doName="AmpSv" daName="q" fc="MX"/>
            <FCDA ldInst="MU" prefix="I01C" lnClass="TCTR" lnInst="3" doName="AmpSv" daName="instMag.i" fc="MX"/>
            <FCDA ldInst="MU" prefix="I01C" lnClass="TCTR" lnInst="3" doName="AmpSv" daName="q" fc="MX"/>
            <FCDA ldInst="MU" prefix="I01N" lnClass="TCTR" lnInst="4" doName="AmpSv" daName="instMag.i" fc="MX"/>
            <FCDA ldInst="MU" prefix="I01N" lnClass="TCTR" lnInst="4" doName="AmpSv" daName="q" fc="MX"/>
          </DataSet>
          <SampledValueControl name="MSVCB01" datSet="PhsMeas1" confRev="1" smvID="MU1_BAY1" smpRate="4800" smpMod="SmpPerSec" nofASDU="1" multicast="true">
            <SmvOpts refreshTime="false" sampleSynchronized="true" sampleRate="false" dataSet="false" security="false"/>
            <IEDName>REL1</IEDName>
          </SampledValueControl>
        </LN0>
        <LN lnClass="LPHD" inst="1" lnType="LPHD_t"/>
        <LN prefix="I01A" lnClass="TCTR" inst="1" lnType="TCTR_t"/><LN prefix="I01B" lnClass="TCTR" inst="2" lnType="TCTR_t"/><LN prefix="I01C" lnClass="TCTR" inst="3" lnType="TCTR_t"/><LN prefix="I01N" lnClass="TCTR" inst="4" lnType="TCTR_t"/>
      </LDevice>
      <LDevice inst="CTRL">
        <LN0 lnClass="LLN0" inst="" lnType="LLN0_t">
          <DataSet name="DS_Pos"><FCDA ldInst="CTRL" lnClass="XCBR" lnInst="1" doName="Pos" daName="stVal" fc="ST"/><FCDA ldInst="CTRL" lnClass="XCBR" lnInst="1" doName="Pos" daName="q" fc="ST"/></DataSet>
          <GSEControl name="GoCB1" datSet="DS_Pos" confRev="2" appID="MU1/CTRL/GoCB1"><IEDName>REL1</IEDName></GSEControl>
        </LN0>
        <LN lnClass="XCBR" inst="1" lnType="XCBR_t"/>
      </LDevice>
    </Server></AccessPoint>
  </IED>
  <IED name="REL1" type="7SX85" manufacturer="SIEMENS" configVersion="V10">
    <AccessPoint name="P1"><Server>
      <LDevice inst="PROT">
        <LN0 lnClass="LLN0" inst="" lnType="LLN0_t">
          <DataSet name="Events"><FCDA ldInst="PROT" lnClass="PTOC" lnInst="1" doName="Op" fc="ST"/></DataSet>
          <DataSet name="DS_Trip"><FCDA ldInst="PROT" lnClass="PTOC" lnInst="1" doName="Op" daName="general" fc="ST"/><FCDA ldInst="PROT" lnClass="PTOC" lnInst="1" doName="Op" daName="q" fc="ST"/></DataSet>
          <GSEControl name="GoCB1" datSet="DS_Trip" confRev="1" appID="REL1/PROT/GoCB1"><IEDName>MU1</IEDName></GSEControl>
          <Inputs>
            <ExtRef desc="CB pos" intAddr="a" iedName="MU1" ldInst="CTRL" lnClass="XCBR" lnInst="1" doName="Pos" daName="stVal" serviceType="GOOSE" srcLDInst="CTRL" srcLNClass="LLN0" srcCBName="GoCB1"/>
            <ExtRef desc="Ia" intAddr="b" iedName="MU1" ldInst="MU" prefix="I01A" lnClass="TCTR" lnInst="1" doName="AmpSv" daName="instMag.i" serviceType="SMV" srcLDInst="MU" srcLNClass="LLN0" srcCBName="MSVCB01"/>
          </Inputs>
        </LN0>
        <LN lnClass="LPHD" inst="1" lnType="LPHD_t"/>
        <LN lnClass="PTOC" inst="1" lnType="PTOC_t"/>
        <LN lnClass="LGOS" inst="1" lnType="LGOS_t"/>
      </LDevice>
    </Server></AccessPoint>
  </IED>
  <DataTypeTemplates>
    <LNodeType id="LLN0_t" lnClass="LLN0"><DO name="Mod" type="ENC_t"/><DO name="Beh" type="ENS_t"/><DO name="Health" type="ENS_t"/></LNodeType>
    <LNodeType id="LPHD_t" lnClass="LPHD"><DO name="PhyHealth" type="ENS_t"/><DO name="Sim" type="SPS_t"/></LNodeType>
    <LNodeType id="TCTR_t" lnClass="TCTR"><DO name="AmpSv" type="SAV_t"/></LNodeType>
    <LNodeType id="XCBR_t" lnClass="XCBR"><DO name="Mod" type="ENC_t"/><DO name="Beh" type="ENS_t"/><DO name="Pos" type="DPC_t"/></LNodeType>
    <LNodeType id="PTOC_t" lnClass="PTOC"><DO name="Mod" type="ENC_t"/><DO name="Beh" type="ENS_t"/><DO name="Health" type="ENS_t"/><DO name="Op" type="ACT_t"/></LNodeType>
    <LNodeType id="LGOS_t" lnClass="LGOS"><DO name="St" type="SPS_t"/><DO name="SimSt" type="SPS_t"/><DO name="NdsCom" type="SPS_t"/><DO name="ConfRevNum" type="INS_t"/><DO name="RxConfRevNum" type="INS_t"/><DO name="DiagErr" type="INS_t"/><DO name="GoCBRef" type="ORG_t"/></LNodeType>
    <DOType id="ENC_t" cdc="ENC"><DA name="stVal" bType="Enum" type="Mod_e" fc="ST"/><DA name="q" bType="Quality" fc="ST"/><DA name="t" bType="Timestamp" fc="ST"/><DA name="ctlModel" bType="Enum" type="ctl_e" fc="CF"/></DOType>
    <DOType id="ENS_t" cdc="ENS"><DA name="stVal" bType="Enum" type="Mod_e" fc="ST"/><DA name="q" bType="Quality" fc="ST"/><DA name="t" bType="Timestamp" fc="ST"/></DOType>
    <DOType id="SPS_t" cdc="SPS"><DA name="stVal" bType="BOOLEAN" fc="ST"/><DA name="q" bType="Quality" fc="ST"/><DA name="t" bType="Timestamp" fc="ST"/></DOType>
    <DOType id="INS_t" cdc="INS"><DA name="stVal" bType="INT32" fc="ST"/><DA name="q" bType="Quality" fc="ST"/><DA name="t" bType="Timestamp" fc="ST"/></DOType>
    <DOType id="DPC_t" cdc="DPC"><DA name="stVal" bType="Dbpos" fc="ST"/><DA name="q" bType="Quality" fc="ST"/><DA name="t" bType="Timestamp" fc="ST"/><DA name="ctlModel" bType="Enum" type="ctl_e" fc="CF"/></DOType>
    <DOType id="ACT_t" cdc="ACT"><DA name="general" bType="BOOLEAN" fc="ST"/><DA name="q" bType="Quality" fc="ST"/><DA name="t" bType="Timestamp" fc="ST"/></DOType>
    <DOType id="SAV_t" cdc="SAV"><DA name="instMag" bType="Struct" type="AV_t" fc="MX"/><DA name="q" bType="Quality" fc="MX"/></DOType>
    <DOType id="ORG_t" cdc="ORG"><DA name="setSrcRef" bType="ObjRef" fc="SP"/></DOType>
    <DAType id="AV_t"><BDA name="i" bType="INT32"/></DAType>
    <EnumType id="Mod_e"><EnumVal ord="1">on</EnumVal><EnumVal ord="3">test</EnumVal><EnumVal ord="5">off</EnumVal></EnumType>
    <EnumType id="ctl_e"><EnumVal ord="0">status-only</EnumVal></EnumType>
  </DataTypeTemplates>
</SCL>
